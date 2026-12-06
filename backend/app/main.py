import asyncio
import base64
from contextlib import asynccontextmanager
import json
import logging
from pathlib import Path
import sys

# Allow running `python backend/app/main.py` directly from any working directory
_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.app.api.routes import auth, campaigns, webhooks
from backend.app.core.config import get_settings
from backend.app.db.models import Call, Campaign, Lead, User
from backend.app.db.session import SessionLocal, init_db
from backend.app.services.compliance import add_dnc
from backend.app.services.llm_agent import VoiceConversationAgent
from backend.app.services.sarvam_voice import SarvamVoicePipeline
from backend.app.services.storage import mulaw_chunks_to_wav, upload_recording_bytes
from backend.app.workers.tasks import apply_call_outcome_and_retry, run_post_call_analysis

logger = logging.getLogger(__name__)
settings = get_settings()

@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://business-voice-agent.onrender.com",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

Path(settings.RECORDINGS_DIR).mkdir(parents=True, exist_ok=True)
app.mount("/recordings", StaticFiles(directory=settings.RECORDINGS_DIR), name="recordings")

app.include_router(auth.router)
app.include_router(campaigns.router)
app.include_router(webhooks.router)


_FRONTEND_DIST = Path(_REPO_ROOT) / "frontend" / "dist"
if (_FRONTEND_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(_FRONTEND_DIST / "assets")), name="frontend-assets")


@app.get("/")
def root():
    index_html = _FRONTEND_DIST / "index.html"
    if index_html.exists():
        return FileResponse(str(index_html))
    return {"service": settings.APP_NAME, "status": "ok", "docs": "/docs"}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.websocket("/ws/voice/{call_id}")
async def voice_stream_ws(websocket: WebSocket, call_id: int) -> None:
    """
    Bidirectional Vobiz <Stream> WebSocket endpoint.
    Bridges live telephony audio to Sarvam Saaras V4 STT -> LangChain Gemini 2.5 Flash -> Sarvam Bulbul V4 Flash TTS.
    """
    await websocket.accept()
    db = SessionLocal()
    try:
        call = db.query(Call).filter(Call.id == call_id).first()
        if not call:
            await websocket.close(code=1008)
            return
        lead = db.query(Lead).filter(Lead.id == call.lead_id).one()
        campaign = db.query(Campaign).filter(Campaign.id == call.campaign_id).one()
        user = db.query(User).filter(User.id == campaign.user_id).one()

        audio_queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        recorded_chunks: list[bytes] = []
        stream_id_holder = {"id": ""}

        async def send_audio(audio_bytes: bytes) -> None:
            recorded_chunks.append(audio_bytes)
            payload = {
                "event": "playAudio",
                "streamId": stream_id_holder["id"],
                "media": {
                    "contentType": "audio/x-mulaw",
                    "sampleRate": 8000,
                    "payload": base64.b64encode(audio_bytes).decode("utf-8"),
                },
            }
            await websocket.send_text(json.dumps(payload))

        async def clear_audio() -> None:
            if stream_id_holder["id"]:
                await websocket.send_text(
                    json.dumps({"event": "clearAudio", "streamId": stream_id_holder["id"]})
                )

        async def hangup(reason: str) -> None:
            if reason == "voicemail":
                apply_call_outcome_and_retry(db, call, "voicemail", 0)
            await websocket.close()

        def handle_opt_out(phone: str, reason: str) -> None:
            add_dnc(db, phone, reason)

        agent = VoiceConversationAgent(
            company_name=user.company_name,
            lead_name=lead.name,
            lead_phone=lead.phone,
            lead_details=lead.details or {},
            script=campaign.script,
            product_info=campaign.product_info,
            booking_link=campaign.booking_link,
            on_opt_out=handle_opt_out,
        )
        pipeline = SarvamVoicePipeline(
            agent=agent,
            company_name=user.company_name,
            lead_name=lead.name,
            send_audio_cb=send_audio,
            hangup_cb=hangup,
            clear_audio_cb=clear_audio,
        )

        stt_task = asyncio.create_task(pipeline.run_stt_loop(audio_queue))
        greeting_started = False

        try:
            while True:
                raw = await websocket.receive_text()
                msg = json.loads(raw)
                event = msg.get("event")
                if event == "start":
                    start_obj = msg.get("start") or {}
                    stream_id_holder["id"] = start_obj.get("streamId") or msg.get("streamId") or ""
                    logger.info("Vobiz stream started for call %s (streamId=%s)", call_id, stream_id_holder["id"])
                    if not greeting_started:
                        greeting_started = True
                        await pipeline.speak_greeting()
                elif event == "media":
                    if not greeting_started:
                        greeting_started = True
                        stream_id_holder["id"] = stream_id_holder["id"] or msg.get("streamId") or ""
                        await pipeline.speak_greeting()
                    b64_audio = msg.get("media", {}).get("payload", "")
                    if b64_audio:
                        raw_bytes = base64.b64decode(b64_audio)
                        recorded_chunks.append(raw_bytes)
                        await audio_queue.put(raw_bytes)
                elif event == "stop":
                    logger.info("Vobiz stream stopped for call %s", call_id)
                    break
        except WebSocketDisconnect:
            logger.info("Vobiz stream disconnected for call %s", call_id)
        except Exception:
            logger.exception("Unhandled error in Vobiz WebSocket for call %s", call_id)
        finally:
            await audio_queue.put(None)
            stt_task.cancel()
            call.transcript = pipeline.transcript
            if recorded_chunks and not call.recording_url:
                wav_bytes = mulaw_chunks_to_wav(recorded_chunks)
                uploaded_url = await asyncio.to_thread(upload_recording_bytes, call.id, wav_bytes)
                if uploaded_url:
                    call.recording_url = uploaded_url
            db.commit()
            if pipeline.transcript:
                try:
                    run_post_call_analysis.delay(call.id)
                except Exception:
                    asyncio.create_task(asyncio.to_thread(run_post_call_analysis, call.id))
    finally:
        db.close()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "backend.app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        reload_dirs=[str(Path(__file__).resolve().parent)],
    )
