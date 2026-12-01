import asyncio
from datetime import datetime, timezone
import hashlib
import hmac
import io
import os
import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# Ensure repo root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

os.environ["DATABASE_URL"] = "sqlite:///./test_voice_platform.db"

from backend.app.db.models import Base, Call, Campaign, Lead, User
from backend.app.db.session import get_db
from backend.app.main import app
from backend.app.services.compliance import add_dnc, is_dnc, is_within_calling_hours, normalize_phone
from backend.app.services.sarvam_voice import SarvamVoicePipeline
from backend.app.services.vobiz import build_stream_xml, verify_vobiz_signature
from backend.app.workers.tasks import apply_call_outcome_and_retry

engine = create_engine("sqlite:///./test_voice_platform.db", connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db


@pytest.fixture(autouse=True)
def reset_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


def test_compliance_dnc_and_hours():
    db = TestingSessionLocal()
    try:
        assert normalize_phone("9876543210") == "+919876543210"
        assert not is_dnc(db, "9876543210")
        add_dnc(db, "9876543210", "requested_opt_out")
        assert is_dnc(db, "+919876543210")

        # 10:00 UTC is 15:30 IST (within 9-20)
        in_hours = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
        assert is_within_calling_hours("Asia/Kolkata", 9, 20, in_hours)

        # 20:00 UTC is 01:30 IST next day (outside 9-20)
        out_hours = datetime(2026, 12, 2, 20, 0, tzinfo=timezone.utc)
        assert not is_within_calling_hours("Asia/Kolkata", 9, 20, out_hours)
    finally:
        db.close()


def test_retry_logic_and_voicemail():
    db = TestingSessionLocal()
    try:
        user = User(email="u@x.com", hashed_password="x")
        db.add(user)
        db.commit()
        db.refresh(user)

        camp = Campaign(user_id=user.id, name="C1", script="Hello", status="running")
        db.add(camp)
        db.commit()
        db.refresh(camp)

        lead = Lead(campaign_id=camp.id, name="Riya", phone="+919999999999", status="calling")
        db.add(lead)
        db.commit()
        db.refresh(lead)

        call1 = Call(lead_id=lead.id, campaign_id=camp.id, status="initiated")
        db.add(call1)
        db.commit()
        db.refresh(call1)

        # Attempt 1 -> +2h
        apply_call_outcome_and_retry(db, call1, "no_answer")
        assert lead.attempts == 1
        assert lead.status == "no_answer"
        assert lead.next_attempt_at is not None

        # Attempt 2 -> +24h
        apply_call_outcome_and_retry(db, call1, "no_answer")
        assert lead.attempts == 2
        assert lead.next_attempt_at is not None

        # Attempt 3 -> stop retrying
        apply_call_outcome_and_retry(db, call1, "no_answer")
        assert lead.attempts == 3
        assert lead.next_attempt_at is None
    finally:
        db.close()


def test_vobiz_xml_and_signature():
    xml = build_stream_xml("wss://example.com/ws/voice/1")
    assert "<Stream" in xml
    assert "wss://example.com/ws/voice/1" in xml

    payload = b"CallStatus=completed&Duration=45"
    sig = hmac.new(b"mysecret", payload, hashlib.sha256).hexdigest()
    assert verify_vobiz_signature(payload, sig, secret="mysecret")
    assert not verify_vobiz_signature(payload, "wrongsig", secret="mysecret")


def test_voice_pipeline_disclosure_and_voicemail():
    class DummyAgent:
        def record_assistant_spoken(self, text): pass
        async def stream_reply_sentences(self, text):
            yield "Hello!"

    hangups = []

    async def send_audio(b: bytes): pass
    async def hangup(reason: str): hangups.append(reason)

    pipeline = SarvamVoicePipeline(
        agent=DummyAgent(),
        company_name="Acme AI",
        lead_name="Aarav",
        send_audio_cb=send_audio,
        hangup_cb=hangup,
    )
    disclosure = pipeline.build_ai_disclosure()
    assert "AI assistant" in disclosure
    assert "Acme AI" in disclosure

    asyncio.run(pipeline.on_stt_event("TRANSCRIPT", "Please leave a message after the tone."))
    assert hangups == ["voicemail"]


def test_api_flow_register_upload_csv_and_dashboard():
    client = TestClient(app)
    reg = client.post("/api/auth/register", json={"email": "founder@acme.io", "password": "secret", "company_name": "Acme"})
    assert reg.status_code == 200
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    camp = client.post("/api/campaigns", json={"name": "Launch", "script": "Pitch product"}, headers=headers)
    assert camp.status_code == 200
    cid = camp.json()["id"]

    csv_content = "name,phone,details\nJohn,+14155550101,Interested in AI\nJane,+919876543211,Startup founder\n"
    upload = client.post(
        f"/api/campaigns/{cid}/upload-csv",
        headers=headers,
        files={"file": ("leads.csv", io.BytesIO(csv_content.encode("utf-8")), "text/csv")},
    )
    assert upload.status_code == 200
    assert upload.json()["created"] == 2

    dash = client.get(f"/api/campaigns/{cid}/dashboard", headers=headers)
    assert dash.status_code == 200
    assert dash.json()["metrics"]["total_leads"] == 2
