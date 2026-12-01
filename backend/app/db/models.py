from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    company_name = Column(String(255), nullable=False, default="")
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    campaigns = relationship("Campaign", back_populates="user", cascade="all, delete-orphan")


class Campaign(Base):
    __tablename__ = "campaigns"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    script = Column(Text, nullable=False)
    product_info = Column(Text, nullable=False, default="")
    booking_link = Column(String(512), nullable=True)
    status = Column(String(32), nullable=False, default="draft", index=True)  # draft, running, paused, completed
    max_concurrency = Column(Integer, nullable=False, default=5)
    timezone = Column(String(64), nullable=False, default="Asia/Kolkata")
    allowed_start_hour = Column(Integer, nullable=False, default=9)
    allowed_end_hour = Column(Integer, nullable=False, default=20)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    user = relationship("User", back_populates="campaigns")
    leads = relationship("Lead", back_populates="campaign", cascade="all, delete-orphan")
    calls = relationship("Call", back_populates="campaign", cascade="all, delete-orphan")


class Lead(Base):
    __tablename__ = "leads"

    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(Integer, ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    phone = Column(String(32), nullable=False, index=True)
    details = Column(JSON, nullable=False, default=dict)
    timezone = Column(String(64), nullable=True)
    status = Column(
        String(32),
        nullable=False,
        default="pending",
        index=True,
    )  # pending, queued, calling, completed, no_answer, busy, failed, voicemail, opted_out, dnc_blocked
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime(timezone=True), nullable=True, index=True)
    dnc_checked = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    campaign = relationship("Campaign", back_populates="leads")
    calls = relationship("Call", back_populates="lead", cascade="all, delete-orphan")


class Call(Base):
    __tablename__ = "calls"

    id = Column(Integer, primary_key=True, index=True)
    lead_id = Column(Integer, ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    campaign_id = Column(Integer, ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    vobiz_call_uuid = Column(String(128), unique=True, nullable=True, index=True)
    status = Column(String(32), nullable=False, default="initiated")  # initiated, ringing, in-progress, completed, busy, no_answer, failed, voicemail
    duration_seconds = Column(Integer, nullable=False, default=0)
    recording_url = Column(String(1024), nullable=True)
    transcript = Column(JSON, nullable=False, default=list)  # list of {"role": "assistant"|"user", "text": "..."}
    analysis = Column(JSON, nullable=True)  # {"interest_level": ..., "wants_demo": ..., "ready_to_buy": ..., "summary": ...}
    started_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    ended_at = Column(DateTime(timezone=True), nullable=True)

    lead = relationship("Lead", back_populates="calls")
    campaign = relationship("Campaign", back_populates="calls")


class DNCEntry(Base):
    __tablename__ = "dnc_entries"

    id = Column(Integer, primary_key=True, index=True)
    phone = Column(String(32), unique=True, nullable=False, index=True)
    reason = Column(String(255), nullable=False, default="user_opt_out")
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
