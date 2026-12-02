from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.db.models import Call, Campaign, Lead
from backend.app.db.session import SessionLocal
from backend.app.services.compliance import is_dnc, is_within_calling_hours, next_allowed_window
from backend.app.services.llm_agent import analyze_transcript
from backend.app.services.vobiz import initiate_outbound_call_sync
from backend.app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def apply_call_outcome_and_retry(
    db: Session,
    call: Call,
    outcome: str,
    duration_seconds: int = 0,
    recording_url: str | None = None,
) -> Lead:
    """
    Update Call & Lead after a telephony outcome webhook.
    Retry policy:
      - no_answer / failed / busy: attempts += 1; if attempts < max (3), schedule +2h then +24h.
      - voicemail: mark voicemail (do not keep hammering).
      - completed: mark completed and deduct metered credits.
    """
    settings = get_settings()
    now = datetime.now(timezone.utc)

    call.status = outcome
    call.duration_seconds = duration_seconds
    if recording_url:
        call.recording_url = recording_url
    call.ended_at = now

    lead = db.query(Lead).filter(Lead.id == call.lead_id).one()
    campaign = db.query(Campaign).filter(Campaign.id == call.campaign_id).one()

    if outcome == "completed":
        lead.status = "completed"
        lead.next_attempt_at = None
    elif outcome == "voicemail":
        lead.status = "voicemail"
        lead.next_attempt_at = None
    elif outcome in ("no_answer", "failed", "busy"):
        lead.attempts += 1
        if lead.attempts >= settings.MAX_RETRY_ATTEMPTS:
            lead.status = outcome
            lead.next_attempt_at = None
        else:
            delay = timedelta(hours=2) if lead.attempts == 1 else timedelta(hours=24)
            lead.status = outcome
            lead.next_attempt_at = now + delay
    else:
        lead.status = outcome

    db.commit()
    db.refresh(lead)
    return lead


@celery_app.task(name="backend.app.workers.tasks.tick_running_campaigns")
def tick_running_campaigns() -> int:
    db = SessionLocal()
    dispatched = 0
    try:
        campaigns = db.query(Campaign).filter(Campaign.status == "running").all()
        for campaign in campaigns:
            dispatched += dispatch_campaign_batch(db, campaign.id)
    finally:
        db.close()
    return dispatched


def dispatch_campaign_batch(db: Session, campaign_id: int) -> int:
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign or campaign.status != "running":
        return 0

    active_calls = (
        db.query(Lead)
        .filter(Lead.campaign_id == campaign_id, Lead.status.in_(["queued", "calling"]))
        .count()
    )
    available_slots = max(0, campaign.max_concurrency - active_calls)
    if available_slots == 0:
        return 0

    now = datetime.now(timezone.utc)
    due_leads = (
        db.query(Lead)
        .filter(
            Lead.campaign_id == campaign_id,
            Lead.status.in_(["pending", "no_answer", "busy", "failed"]),
            or_(Lead.next_attempt_at.is_(None), Lead.next_attempt_at <= now),
        )
        .order_by(Lead.id.asc())
        .limit(available_slots)
        .all()
    )

    queued_count = 0
    for lead in due_leads:
        if is_dnc(db, lead.phone):
            lead.status = "dnc_blocked"
            lead.dnc_checked = True
            continue

        tz = lead.timezone or campaign.timezone
        if not is_within_calling_hours(tz, campaign.allowed_start_hour, campaign.allowed_end_hour, now):
            lead.next_attempt_at = next_allowed_window(tz, campaign.allowed_start_hour, now)
            continue

        lead.dnc_checked = True
        lead.status = "queued"
        queued_count += 1
        place_single_call.delay(lead.id)

    db.commit()
    return queued_count


@celery_app.task(name="backend.app.workers.tasks.place_single_call")
def place_single_call(lead_id: int) -> int | None:
    settings = get_settings()
    db = SessionLocal()
    try:
        lead = db.query(Lead).filter(Lead.id == lead_id).first()
        if not lead:
            return None
        campaign = db.query(Campaign).filter(Campaign.id == lead.campaign_id).first()
        if not campaign or campaign.status != "running":
            lead.status = "pending"
            db.commit()
            return None

        call = Call(lead_id=lead.id, campaign_id=campaign.id, status="initiated")
        db.add(call)
        lead.status = "calling"
        db.commit()
        db.refresh(call)

        base = settings.PUBLIC_BASE_URL.rstrip("/")
        answer_url = f"{base}/api/webhooks/vobiz/answer?call_id={call.id}"
        status_url = f"{base}/api/webhooks/vobiz/status?call_id={call.id}"

        try:
            resp = initiate_outbound_call_sync(
                to_phone=lead.phone,
                answer_url=answer_url,
                status_url=status_url,
            )
            call.vobiz_call_uuid = resp.get("call_uuid") or resp.get("request_uuid")
            db.commit()
        except Exception as exc:
            logger.exception("Failed to initiate Vobiz call for lead %s: %s", lead_id, exc)
            call.analysis = {"summary": f"Call initiation failed: {exc}"}
            apply_call_outcome_and_retry(db, call, "failed", 0)
            raise
        return call.id
    finally:
        db.close()


@celery_app.task(name="backend.app.workers.tasks.run_post_call_analysis")
def run_post_call_analysis(call_id: int) -> dict | None:
    db = SessionLocal()
    try:
        call = db.query(Call).filter(Call.id == call_id).first()
        if not call:
            return None
        analysis = asyncio.run(analyze_transcript(call.transcript or []))
        call.analysis = analysis
        db.commit()
        return analysis
    finally:
        db.close()
