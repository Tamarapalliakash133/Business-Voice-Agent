from __future__ import annotations

import asyncio
import audioop
import io
import logging
import re
from typing import Awaitable, Callable
import wave

import httpx

from backend.app.core.config import get_settings
from backend.app.services.llm_agent import VoiceConversationAgent

logger = logging.getLogger(__name__)

VOICEMAIL_PATTERNS = re.compile(
    r"(leave a message|after the tone|after the beep|not available|voicemail|mailbox is full|cannot take your call)",
    re.IGNORECASE,
)
INCOMPLETE_ENDING_RE = re.compile(r"(,|and|but|so|or|because|if|when|actually|like|um|uh)$", re.IGNORECASE)


def _mulaw_to_wav_bytes(mulaw_bytes: bytes, sample_rate: int = 8000) -> bytes:
    """Convert raw 8kHz mu-law telephony audio to 16-bit PCM WAV for Rapid Router STT."""
    pcm = audioop.ulaw2lin(mulaw_bytes, 2)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


class SarvamVoicePipeline:
    """
    Full-duplex voice pipeline routed through Rapid Router (https://rapidrouter.ai/api/v1):
      Vobiz Audio -> Sarvam STT (sarvam/saarika-v2) -> LangChain Gemini 2.5 Flash (google/gemini-2.5-flash)
      -> Sarvam TTS (sarvam/bulbul-v3) -> Vobiz Audio

    Includes:
      - Mandatory AI disclosure at call start
      - Barge-in handling (VAD START_SPEECH cancels active TTS/LLM & keeps only spoken history)
      - Adaptive mid-sentence pause timeout (450ms complete vs 950ms incomplete clause)
      - Voicemail detection & immediate hangup
    """

    def __init__(
        self,
        agent: VoiceConversationAgent,
        company_name: str,
        lead_name: str,
        send_audio_cb: Callable[[bytes], Awaitable[None]],
        hangup_cb: Callable[[str], Awaitable[None]],
    ) -> None:
        self.settings = get_settings()
        self.agent = agent
        self.company_name = company_name
        self.lead_name = lead_name
        self.send_audio_cb = send_audio_cb
        self.hangup_cb = hangup_cb

        self.transcript: list[dict[str, str]] = []
        self._speaking_task: asyncio.Task[None] | None = None
        self._turn_timer_task: asyncio.Task[None] | None = None
        self._utterance_buffer: list[str] = []
        self._spoken_sentences: list[str] = []
        self._is_speaking = False
        self._closed = False
        self._http = httpx.AsyncClient(
            base_url=self.settings.RAPIDROUTER_BASE_URL.rstrip("/"),
            headers={"Authorization": f"Bearer {self.settings.RAPIDROUTER_API_KEY}"},
            timeout=20.0,
        )

    def build_ai_disclosure(self) -> str:
        company = self.company_name or "our team"
        return (
            f"Hi {self.lead_name}, this is an AI assistant calling from {company}. "
            "This call may be recorded for quality purposes. Do you have a quick minute to chat?"
        )

    async def synthesize_and_stream(self, text: str) -> None:
        """Synthesize a sentence via Rapid Router Sarvam TTS (sarvam/bulbul-v3) and stream audio."""
        if self._closed or not text.strip():
            return
        resp = await self._http.post(
            "/audio/speech",
            json={
                "model": self.settings.SARVAM_TTS_MODEL,
                "input": text,
                "voice": self.settings.SARVAM_TTS_SPEAKER,
                "language": self.settings.SARVAM_LANGUAGE_CODE,
            },
        )
        resp.raise_for_status()
        audio_bytes = resp.content
        chunk_size = 3200
        for i in range(0, len(audio_bytes), chunk_size):
            if self._closed:
                break
            await self.send_audio_cb(audio_bytes[i : i + chunk_size])

    async def transcribe_chunk(self, mulaw_bytes: bytes) -> str:
        """Transcribe buffered speech via Rapid Router Sarvam STT (sarvam/saarika-v2)."""
        wav_bytes = _mulaw_to_wav_bytes(mulaw_bytes)
        files = {"file": ("audio.wav", wav_bytes, "audio/wav")}
        data = {
            "model": self.settings.SARVAM_STT_MODEL,
            "language": self.settings.SARVAM_LANGUAGE_CODE,
        }
        resp = await self._http.post("/audio/transcriptions", data=data, files=files)
        resp.raise_for_status()
        payload = resp.json()
        return (payload.get("text") or "").strip()

    async def speak_greeting(self) -> None:
        greeting = self.build_ai_disclosure()
        self._speaking_task = asyncio.create_task(self._speak_static(greeting))

    async def _speak_static(self, text: str) -> None:
        self._is_speaking = True
        self._spoken_sentences = []
        try:
            await self.synthesize_and_stream(text)
            self._spoken_sentences.append(text)
            self.agent.record_assistant_spoken(text)
            self.transcript.append({"role": "assistant", "text": text})
        except asyncio.CancelledError:
            partial = " ".join(self._spoken_sentences).strip()
            if partial:
                self.agent.record_assistant_spoken(partial)
                self.transcript.append({"role": "assistant", "text": partial})
            raise
        finally:
            self._is_speaking = False

    async def handle_barge_in(self) -> None:
        """Stop TTS playback and cancel LLM generation immediately when user starts speaking."""
        if self._turn_timer_task and not self._turn_timer_task.done():
            self._turn_timer_task.cancel()
        if self._speaking_task and not self._speaking_task.done():
            logger.debug("Barge-in detected: cancelling active assistant speech")
            self._speaking_task.cancel()
            try:
                await self._speaking_task
            except asyncio.CancelledError:
                pass

    async def on_stt_event(self, event_type: str, text: str = "") -> None:
        """
        Process VAD & transcript events:
          - START_SPEECH: trigger barge-in if assistant is speaking
          - TRANSCRIPT: check voicemail, buffer mid-sentence pauses with adaptive timeout
          - END_SPEECH: finalize turn after adaptive pause
        """
        if self._closed:
            return

        if event_type == "START_SPEECH":
            await self.handle_barge_in()
            return

        if text.strip():
            if VOICEMAIL_PATTERNS.search(text):
                logger.info("Voicemail detected (%s); hanging up.", text)
                self._closed = True
                await self.hangup_cb("voicemail")
                return
            self._utterance_buffer.append(text.strip())

        if event_type in ("TRANSCRIPT", "END_SPEECH") and self._utterance_buffer:
            joined = " ".join(self._utterance_buffer).strip()
            timeout = 0.95 if INCOMPLETE_ENDING_RE.search(joined) else 0.45
            if self._turn_timer_task and not self._turn_timer_task.done():
                self._turn_timer_task.cancel()
            self._turn_timer_task = asyncio.create_task(self._flush_user_turn_after(timeout))

    async def _flush_user_turn_after(self, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return

        user_text = " ".join(self._utterance_buffer).strip()
        self._utterance_buffer.clear()
        if not user_text or self._closed:
            return

        self.transcript.append({"role": "user", "text": user_text})
        self._speaking_task = asyncio.create_task(self._respond_to_user(user_text))

    async def _respond_to_user(self, user_text: str) -> None:
        self._is_speaking = True
        self._spoken_sentences = []
        try:
            async for sentence in self.agent.stream_reply_sentences(user_text):
                if self._closed:
                    break
                await self.synthesize_and_stream(sentence)
                self._spoken_sentences.append(sentence)
        except asyncio.CancelledError:
            logger.debug("Assistant response cancelled due to barge-in")
        finally:
            spoken = " ".join(self._spoken_sentences).strip()
            if spoken:
                self.agent.record_assistant_spoken(spoken)
                self.transcript.append({"role": "assistant", "text": spoken})
            self._is_speaking = False

    async def run_stt_loop(self, audio_queue: asyncio.Queue[bytes | None]) -> None:
        """
        Energy-based VAD + Rapid Router Sarvam STT loop.
        Detects speech onset for immediate barge-in and flushes voiced segments on silence.
        """
        speech_buf = bytearray()
        in_speech = False
        silence_frames = 0
        speech_threshold = 450  # RMS threshold on 16-bit PCM

        try:
            while not self._closed:
                chunk = await audio_queue.get()
                if chunk is None:
                    if speech_buf:
                        text = await self.transcribe_chunk(bytes(speech_buf))
                        if text:
                            await self.on_stt_event("TRANSCRIPT", text)
                    break

                pcm = audioop.ulaw2lin(chunk, 2)
                rms = audioop.rms(pcm, 2)

                if rms >= speech_threshold:
                    if not in_speech:
                        in_speech = True
                        await self.on_stt_event("START_SPEECH")
                    silence_frames = 0
                    speech_buf.extend(chunk)
                elif in_speech:
                    speech_buf.extend(chunk)
                    silence_frames += 1
                    # ~500ms of silence (assuming ~20-40ms frames -> ~15 frames)
                    if silence_frames >= 15:
                        in_speech = False
                        silence_frames = 0
                        segment = bytes(speech_buf)
                        speech_buf.clear()
                        if len(segment) > 1600:
                            text = await self.transcribe_chunk(segment)
                            if text:
                                await self.on_stt_event("TRANSCRIPT", text)
        finally:
            await self._http.aclose()
