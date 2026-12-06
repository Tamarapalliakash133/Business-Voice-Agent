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


async def check_public_webhook_reachable() -> None:
    """Verify PUBLIC_BASE_URL is live and forwarding to this FastAPI server before dialing."""
    settings = get_settings()
    base = settings.PUBLIC_BASE_URL.rstrip("/")
    if "localhost" in base or "127.0.0.1" in base:
        raise RuntimeError(
            f"PUBLIC_BASE_URL ({base}) is local; Vobiz cannot reach localhost. Run `ngrok http 8000` and set PUBLIC_BASE_URL in .env."
        )
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(f"{base}/health")
            if resp.status_code != 200 or "ok" not in resp.text:
                raise RuntimeError(
                    f"PUBLIC_BASE_URL ({base}) returned HTTP {resp.status_code} instead of FastAPI /health. Check that PUBLIC_BASE_URL points to your live backend URL."
                )
    except httpx.HTTPError as exc:
        raise RuntimeError(f"PUBLIC_BASE_URL ({base}) is unreachable: {exc}") from exc


def _build_call_request(
    to_phone: str,
    answer_url: str,
    status_url: str,
    from_phone: str | None = None,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    settings = get_settings()
    caller_id = from_phone or settings.VOBIZ_CALLER_ID
    if not settings.VOBIZ_AUTH_ID or not settings.VOBIZ_AUTH_TOKEN or not caller_id:
        raise ValueError("Missing Vobiz credentials (VOBIZ_AUTH_ID, VOBIZ_AUTH_TOKEN, or VOBIZ_CALLER_ID).")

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
    }
    url = f"{settings.VOBIZ_BASE_URL.rstrip('/')}/Account/{settings.VOBIZ_AUTH_ID}/Call/"
    return url, headers, payload


def initiate_outbound_call_sync(
    to_phone: str,
    answer_url: str,
    status_url: str,
    from_phone: str | None = None,
) -> dict[str, Any]:
    url, headers, payload = _build_call_request(to_phone, answer_url, status_url, from_phone)
    with httpx.Client(timeout=15.0) as client:
        resp = client.post(url, json=payload, headers=headers)
        if resp.status_code >= 400:
            raise RuntimeError(f"Vobiz API error {resp.status_code}: {resp.text}")
        return resp.json()


async def initiate_outbound_call(
    to_phone: str,
    answer_url: str,
    status_url: str,
    from_phone: str | None = None,
) -> dict[str, Any]:
    url, headers, payload = _build_call_request(to_phone, answer_url, status_url, from_phone)
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code >= 400:
            raise RuntimeError(f"Vobiz API error {resp.status_code}: {resp.text}")
        return resp.json()
