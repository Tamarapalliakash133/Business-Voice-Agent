from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
import pytz
from sqlalchemy.orm import Session

from backend.app.db.models import DNCEntry, Lead


def normalize_phone(phone: str) -> str:
    digits = re.sub(r"[^\d+]", "", phone.strip())
    if not digits.startswith("+"):
        # Default to +91 for 10-digit Indian numbers, +1 otherwise if 10 digits with US prefix, etc.
        if len(digits) == 10:
            digits = f"+91{digits}"
        else:
            digits = f"+{digits}"
    return digits


def is_dnc(db: Session, phone: str) -> bool:
    norm = normalize_phone(phone)
    return db.query(DNCEntry).filter(DNCEntry.phone == norm).first() is not None


def add_dnc(db: Session, phone: str, reason: str = "user_opt_out") -> DNCEntry:
    norm = normalize_phone(phone)
    existing = db.query(DNCEntry).filter(DNCEntry.phone == norm).first()
    if existing:
        return existing
    entry = DNCEntry(phone=norm, reason=reason)
    db.add(entry)
    db.query(Lead).filter(Lead.phone == norm).update({"status": "opted_out"})
    db.commit()
    db.refresh(entry)
    return entry


def is_within_calling_hours(
    tz_name: str = "Asia/Kolkata",
    start_hour: int = 9,
    end_hour: int = 20,
    now_utc: datetime | None = None,
) -> bool:
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    try:
        tz = pytz.timezone(tz_name)
    except pytz.UnknownTimeZoneError:
        tz = pytz.timezone("Asia/Kolkata")
    local_now = now.astimezone(tz)
    return start_hour <= local_now.hour < end_hour


def next_allowed_window(
    tz_name: str = "Asia/Kolkata",
    start_hour: int = 9,
    now_utc: datetime | None = None,
) -> datetime:
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    try:
        tz = pytz.timezone(tz_name)
    except pytz.UnknownTimeZoneError:
        tz = pytz.timezone("Asia/Kolkata")
    local_now = now.astimezone(tz)
    target = local_now.replace(hour=start_hour, minute=0, second=0, microsecond=0)
    if local_now.hour >= start_hour:
        target = target + timedelta(days=1)
    return target.astimezone(timezone.utc)
