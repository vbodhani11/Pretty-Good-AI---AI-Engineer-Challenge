from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ASSESSMENT_NUMBER = "+18054398008"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_phone_number: str = ""
    public_base_url: str = ""
    openai_api_key: str = ""

    realtime_model: str = "gpt-realtime-2.1"
    analysis_model: str = "gpt-5-mini"
    realtime_voice: str = "marin"
    artifacts_dir: Path = Field(default=Path("artifacts"))

    @field_validator("public_base_url")
    @classmethod
    def strip_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")

    def require_runtime_credentials(self) -> None:
        missing = [
            name
            for name, value in {
                "TWILIO_ACCOUNT_SID": self.twilio_account_sid,
                "TWILIO_AUTH_TOKEN": self.twilio_auth_token,
                "TWILIO_PHONE_NUMBER": self.twilio_phone_number,
                "PUBLIC_BASE_URL": self.public_base_url,
                "OPENAI_API_KEY": self.openai_api_key,
            }.items()
            if not value
        ]
        if missing:
            raise RuntimeError(f"Missing required environment variables: {', '.join(missing)}")


@lru_cache
def get_settings() -> Settings:
    return Settings()
