from __future__ import annotations

import audioop
import io
import logging
from pathlib import Path
import wave

import httpx
from supabase import Client, create_client

from backend.app.core.config import get_settings

logger = logging.getLogger(__name__)


def _get_supabase_client() -> Client | None:
    settings = get_settings()
    if not settings.SUPABASE_URL or not settings.SUPABASE_KEY or "your-project-id" in settings.SUPABASE_URL:
        return None
    return create_client(settings.SUPABASE_URL, settings.SUPABASE_KEY)


def mulaw_chunks_to_wav(chunks: list[bytes], sample_rate: int = 8000) -> bytes:
    """Convert raw 8kHz mu-law audio chunks into a standard 16-bit PCM WAV file."""
    raw_mulaw = b"".join(chunks)
    if not raw_mulaw:
        return b""
    pcm = audioop.ulaw2lin(raw_mulaw, 2)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def upload_recording_bytes(call_id: int, wav_bytes: bytes) -> str | None:
    """
    Upload call recording WAV bytes to Supabase Storage.
    Falls back to local disk (/recordings/call_{id}.wav) if Supabase is not configured.
    """
    if not wav_bytes:
        return None

    settings = get_settings()
    object_path = f"calls/call_{call_id}.wav"
    client = _get_supabase_client()

    if client is not None:
        try:
            bucket = settings.SUPABASE_RECORDINGS_BUCKET
            client.storage.from_(bucket).upload(
                path=object_path,
                file=wav_bytes,
                file_options={"content-type": "audio/wav", "upsert": "true"},
            )
            if settings.SUPABASE_PUBLIC_BUCKET:
                return client.storage.from_(bucket).get_public_url(object_path)
            signed = client.storage.from_(bucket).create_signed_url(object_path, 60 * 60 * 24 * 7)
            return signed.get("signedURL") or signed.get("signedUrl")
        except Exception:
            logger.exception("Supabase recording upload failed for call %s; falling back to local disk.", call_id)

    # Local fallback
    recordings_dir = Path(settings.RECORDINGS_DIR)
    recordings_dir.mkdir(parents=True, exist_ok=True)
    local_file = recordings_dir / f"call_{call_id}.wav"
    local_file.write_bytes(wav_bytes)
    return f"/recordings/call_{call_id}.wav"


def mirror_remote_recording(call_id: int, remote_url: str) -> str:
    """Download a telephony provider recording URL and store it in Supabase Storage."""
    client = _get_supabase_client()
    if client is None or not remote_url:
        return remote_url
    try:
        with httpx.Client(timeout=20.0) as http:
            resp = http.get(remote_url)
            resp.raise_for_status()
            uploaded = upload_recording_bytes(call_id, resp.content)
            return uploaded or remote_url
    except Exception:
        logger.exception("Failed to mirror remote recording %s to Supabase", remote_url)
        return remote_url
