import logging
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.db.models import Call
from backend.app.db.session import get_db
from backend.app.services.storage import mirror_remote_recording
from backend.app.services.vobiz import build_hangup_xml, build_stream_xml, verify_vobiz_signature
from backend.app.workers.tasks import apply_call_outcome_and_retry, run_post_call_analysis

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


@router.api_route("/vobiz/answer", methods=["GET", "POST"])
async def vobiz_answer(
    call_id: int,
    request: Request,
    x_vobiz_signature: str | None = Header(default=None),
):
    body = await request.body()
    if not verify_vobiz_signature(body, x_vobiz_signature):
        raise HTTPException(status_code=403, detail="Invalid Vobiz signature")

    settings = get_settings()
    ws_base = settings.PUBLIC_BASE_URL.replace("https://", "wss://").replace("http://", "ws://").rstrip("/")
    ws_url = f"{ws_base}/ws/voice/{call_id}"
    xml = build_stream_xml(ws_url)
    logger.info("Vobiz answer webhook for call %s -> %s", call_id, ws_url)
    return Response(content=xml, media_type="application/xml")


@router.post("/vobiz/status")
async def vobiz_status(
    call_id: int,
    request: Request,
    x_vobiz_signature: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    body = await request.body()
    if not verify_vobiz_signature(body, x_vobiz_signature):
        raise HTTPException(status_code=403, detail="Invalid Vobiz signature")

    form = await request.form()
    raw_status = str(form.get("CallStatus") or form.get("HangupCause") or "completed").lower()
    duration = int(form.get("Duration") or form.get("BillDuration") or 0)
    recording_url = form.get("RecordUrl") or form.get("RecordingUrl")

    status_map = {
        "completed": "completed",
        "answered": "completed",
        "no-answer": "no_answer",
        "no_answer": "no_answer",
        "busy": "busy",
        "failed": "failed",
        "voicemail": "voicemail",
    }
    outcome = status_map.get(raw_status, "failed")

    call = db.query(Call).filter(Call.id == call_id).first()
    if not call:
        return Response(content=build_hangup_xml(), media_type="application/xml")

    stored_recording_url = (
        mirror_remote_recording(call.id, str(recording_url)) if recording_url else None
    )

    apply_call_outcome_and_retry(
        db=db,
        call=call,
        outcome=outcome,
        duration_seconds=duration,
        recording_url=stored_recording_url,
    )

    if outcome == "completed" and call.transcript:
        try:
            run_post_call_analysis.delay(call.id)
        except Exception:
            run_post_call_analysis(call.id)

    return {"ok": True, "outcome": outcome}
