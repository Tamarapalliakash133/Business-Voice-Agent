import asyncio
import csv
import io
import json
import logging
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user
from backend.app.db.models import Call, Campaign, Lead, User
from backend.app.db.session import get_db
from backend.app.services.compliance import is_dnc, normalize_phone
from backend.app.services.vobiz import check_public_webhook_reachable
from backend.app.workers.tasks import dispatch_campaign_batch, place_single_call

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/campaigns", tags=["campaigns"])


class CampaignCreate(BaseModel):
    name: str
    script: str
    product_info: str = ""
    booking_link: str | None = None
    max_concurrency: int = 5
    timezone: str = "Asia/Kolkata"
    allowed_start_hour: int = 9
    allowed_end_hour: int = 20


class TestCallRequest(BaseModel):
    name: str
    phone: str
    details: dict = {}


@router.post("")
def create_campaign(body: CampaignCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    campaign = Campaign(
        user_id=user.id,
        name=body.name,
        script=body.script,
        product_info=body.product_info,
        booking_link=body.booking_link,
        max_concurrency=max(1, min(body.max_concurrency, 50)),
        timezone=body.timezone,
        allowed_start_hour=body.allowed_start_hour,
        allowed_end_hour=body.allowed_end_hour,
    )
    db.add(campaign)
    db.commit()
    db.refresh(campaign)
    return {
        "id": campaign.id,
        "name": campaign.name,
        "status": campaign.status,
        "max_concurrency": campaign.max_concurrency,
        "created_at": campaign.created_at,
    }


@router.get("")
def list_campaigns(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    campaigns = db.query(Campaign).filter(Campaign.user_id == user.id).order_by(Campaign.id.desc()).all()
    return [
        {
            "id": c.id,
            "name": c.name,
            "status": c.status,
            "max_concurrency": c.max_concurrency,
            "timezone": c.timezone,
            "lead_count": len(c.leads),
            "created_at": c.created_at,
        }
        for c in campaigns
    ]


@router.post("/{campaign_id}/upload-csv")
async def upload_leads_csv(
    campaign_id: int,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id, Campaign.user_id == user.id).first()
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    raw = (await file.read()).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(raw))
    created = 0
    dnc_skipped = 0

    for row in reader:
        name = (row.get("name") or row.get("Name") or "Customer").strip()
        phone_raw = (row.get("phone") or row.get("Phone") or "").strip()
        if not phone_raw:
            continue
        phone = normalize_phone(phone_raw)
        details_raw = row.get("details") or row.get("Details") or ""
        try:
            details = json.loads(details_raw) if details_raw.startswith("{") else {"notes": details_raw}
        except json.JSONDecodeError:
            details = {"notes": details_raw}

        blocked = is_dnc(db, phone)
        lead = Lead(
            campaign_id=campaign.id,
            name=name,
            phone=phone,
            details=details,
            timezone=row.get("timezone") or campaign.timezone,
            status="dnc_blocked" if blocked else "pending",
            dnc_checked=True,
        )
        db.add(lead)
        if blocked:
            dnc_skipped += 1
        else:
            created += 1

    db.commit()
    return {"created": created, "dnc_blocked": dnc_skipped}


@router.post("/{campaign_id}/start")
def start_campaign(campaign_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id, Campaign.user_id == user.id).first()
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    campaign.status = "running"
    db.commit()
    queued = dispatch_campaign_batch(db, campaign.id)
    return {"status": campaign.status, "queued_now": queued}


@router.post("/{campaign_id}/pause")
def pause_campaign(campaign_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id, Campaign.user_id == user.id).first()
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")
    campaign.status = "paused"
    db.commit()
    return {"status": campaign.status}


@router.post("/{campaign_id}/test-call")
async def trigger_single_test_call(
    campaign_id: int,
    body: TestCallRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id, Campaign.user_id == user.id).first()
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    try:
        await check_public_webhook_reachable()
    except Exception as exc:
        logger.error("Test call preflight failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))

    lead = Lead(
        campaign_id=campaign.id,
        name=body.name,
        phone=normalize_phone(body.phone),
        details=body.details,
        timezone=campaign.timezone,
        status="queued",
        dnc_checked=True,
    )
    campaign.status = "running"
    db.add(lead)
    db.commit()
    db.refresh(lead)
    try:
        call_id = await asyncio.to_thread(place_single_call, lead.id)
    except Exception as exc:
        logger.error("Test call Vobiz initiation failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return {"lead_id": lead.id, "call_id": call_id, "status": "calling"}


@router.get("/{campaign_id}/dashboard")
def campaign_dashboard(campaign_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id, Campaign.user_id == user.id).first()
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    leads = db.query(Lead).filter(Lead.campaign_id == campaign.id).order_by(Lead.id.desc()).all()
    calls = db.query(Call).filter(Call.campaign_id == campaign.id).order_by(Call.id.desc()).all()

    latest_call_by_lead: dict[int, Call] = {}
    for call in calls:
        if call.lead_id not in latest_call_by_lead:
            latest_call_by_lead[call.lead_id] = call

    interested = 0
    wants_demo = 0
    ready_to_buy = 0
    lead_rows = []

    for lead in leads:
        c = latest_call_by_lead.get(lead.id)
        analysis = c.analysis if c and c.analysis else {}
        if analysis.get("interest_level") in ("high", "medium"):
            interested += 1
        if analysis.get("wants_demo"):
            wants_demo += 1
        if analysis.get("ready_to_buy"):
            ready_to_buy += 1

        lead_rows.append(
            {
                "id": lead.id,
                "name": lead.name,
                "phone": lead.phone,
                "status": lead.status,
                "attempts": lead.attempts,
                "next_attempt_at": lead.next_attempt_at,
                "call_id": c.id if c else None,
                "duration_seconds": c.duration_seconds if c else 0,
                "recording_url": c.recording_url if c else None,
                "transcript": c.transcript if c else [],
                "analysis": analysis,
            }
        )

    return {
        "campaign": {
            "id": campaign.id,
            "name": campaign.name,
            "status": campaign.status,
            "max_concurrency": campaign.max_concurrency,
        },
        "metrics": {
            "total_leads": len(leads),
            "completed": sum(1 for l in leads if l.status == "completed"),
            "interested": interested,
            "wants_demo": wants_demo,
            "ready_to_buy": ready_to_buy,
        },
        "leads": lead_rows,
    }
