import asyncio
import base64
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
from backend.app.workers.tasks import apply_call_outcome_and_retry, run_post_call_analysis

logger = logging.getLogger(__name__)
settings = get_settings()

app = FastAPI(title=settings.APP_NAME)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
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


@app.on_event("startup")
def on_startup() -> None:
    init_db()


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

        async def send_audio(audio_bytes: bytes) -> None:
            payload = {
                "event": "playAudio",
                "media": {
                    "contentType": "audio/x-mulaw",
                    "sampleRate": 8000,
                    "payload": base64.b64encode(audio_bytes).decode("utf-8"),
                },
            }
            await websocket.send_text(json.dumps(payload))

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
        )

        stt_task = asyncio.create_task(pipeline.run_stt_loop(audio_queue))
        await pipeline.speak_greeting()

        try:
            while True:
                raw = await websocket.receive_text()
                msg = json.loads(raw)
                event = msg.get("event")
                if event == "media":
                    b64_audio = msg.get("media", {}).get("payload", "")
                    if b64_audio:
                        await audio_queue.put(base64.b64decode(b64_audio))
                elif event == "stop":
                    break
        except WebSocketDisconnect:
            logger.info("Vobiz stream disconnected for call %s", call_id)
        finally:
            await audio_queue.put(None)
            stt_task.cancel()
            call.transcript = pipeline.transcript
            db.commit()
            if pipeline.transcript:
                run_post_call_analysis.delay(call.id)
    finally:
        db.close()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.app.main:app", host="0.0.0.0", port=8000, reload=True)
