from __future__ import annotations

import hashlib
import hmac
from typing import Any
from xml.sax.saxutils import escape
import httpx

from backend.app.core.config import get_settings


def verify_vobiz_signature(payload: bytes, signature: str | None, secret: str | None = None) -> bool:
    settings = get_settings()
    key = secret if secret is not None else settings.VOBIZ_WEBHOOK_SECRET
    if not key:
        return True  # Skip verification only when secret is not configured (local dev)
    if not signature:
        return False
    expected = hmac.new(key.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def build_stream_xml(ws_url: str) -> str:
    safe_url = escape(ws_url)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        f'<Stream bidirectional="true" keepCallAlive="true" contentType="audio/x-mulaw;rate=8000">{safe_url}</Stream>'
        "</Response>"
    )


def build_hangup_xml(message: str | None = None) -> str:
    speak = f"<Speak>{escape(message)}</Speak>" if message else ""
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{speak}<Hangup/></Response>'


async def initiate_outbound_call(
    to_phone: str,
    answer_url: str,
    status_url: str,
    from_phone: str | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    caller_id = from_phone or settings.VOBIZ_CALLER_ID
    headers = {
        "X-Auth-ID": settings.VOBIZ_AUTH_ID,
        "X-Auth-Token": settings.VOBIZ_AUTH_TOKEN,
        "Content-Type": "application/json",
    }
    payload = {
        "from": caller_id,
        "to": to_phone,
        "answer_url": answer_url,
        "answer_method": "POST",
        "hangup_url": status_url,
        "hangup_method": "POST",
        "status_url": status_url,
        "record": True,
    }
    url = f"{settings.VOBIZ_BASE_URL.rstrip('/')}/calls"
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
        return resp.json()
