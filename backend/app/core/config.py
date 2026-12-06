from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_NAME: str = "AI Voice Outreach Platform"
    SECRET_KEY: str = "change-me-in-production-super-secret-key"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24

    # Database (defaults to SQLite for local quickstart; use postgresql+psycopg2://... in prod)
    DATABASE_URL: str = "sqlite:///./voice_platform.db"

    # Redis & Celery
    REDIS_URL: str = "redis://localhost:6379/0"

    # Rapid Router Unified AI Gateway (Gemini 2.5 Flash + Sarvam STT/TTS)
    RAPIDROUTER_API_KEY: str = ""
    RAPIDROUTER_BASE_URL: str = "https://rapidrouter.ai/api/v1"
    GEMINI_MODEL: str = "google/gemini-2.5-flash"

    # Sarvam AI via Rapid Router
    SARVAM_STT_MODEL: str = "sarvam/saarika-v2"
    SARVAM_TTS_MODEL: str = "sarvam/bulbul-v3"
    SARVAM_TTS_SPEAKER: str = "ritu"
    SARVAM_LANGUAGE_CODE: str = "en-IN"

    # Vobiz Telephony
    VOBIZ_BASE_URL: str = "https://api.vobiz.ai/api/v1"
    VOBIZ_AUTH_ID: str = ""
    VOBIZ_AUTH_TOKEN: str = ""
    VOBIZ_CALLER_ID: str = ""
    VOBIZ_WEBHOOK_SECRET: str = ""

    # Public URL for Vobiz webhooks & WebSocket stream
    PUBLIC_BASE_URL: str = "http://localhost:8000"
    RENDER_EXTERNAL_URL: str = ""

    def model_post_init(self, __context: object) -> None:
        if self.RENDER_EXTERNAL_URL and (
            self.PUBLIC_BASE_URL == "http://localhost:8000"
            or "ngrok" in self.PUBLIC_BASE_URL
        ):
            self.PUBLIC_BASE_URL = self.RENDER_EXTERNAL_URL.rstrip("/")

    # Concurrency & Calling Rules
    DEFAULT_MAX_CONCURRENCY: int = 5
    MAX_RETRY_ATTEMPTS: int = 3
    ALLOWED_CALL_START_HOUR: int = 9
    ALLOWED_CALL_END_HOUR: int = 20

    # Local Recording Storage (free tier / local disk)
    RECORDINGS_DIR: str = "./recordings"

    # Supabase Storage (Call Recordings)
    SUPABASE_URL: str = ""
    SUPABASE_KEY: str = ""
    SUPABASE_RECORDINGS_BUCKET: str = "recordings"
    SUPABASE_PUBLIC_BUCKET: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
