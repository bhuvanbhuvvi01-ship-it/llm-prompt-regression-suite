from functools import lru_cache
from typing import Literal

from pydantic import Field, PostgresDsn
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration from environment variables (and a .env file when present)."""

    model_config = SettingsConfigDict(env_file=("../../.env", ".env"), extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    database_url: PostgresDsn
    jwt_secret: str = Field(min_length=32)
    session_ttl_hours: int = Field(default=12, ge=1, le=24 * 30)
    # None = secure cookies in production only. Set explicitly when serving plain HTTP behind a proxy.
    cookie_secure: bool | None = None
    cors_origins: str = "http://localhost:3500"
    rate_limit_per_minute: int = Field(default=240, ge=1)
    auth_rate_limit_per_minute: int = Field(default=10, ge=1)
    run_rate_limit_per_minute: int = Field(default=30, ge=1)

    # Background worker. With EMBEDDED_WORKER=true the API process executes runs itself, so a
    # deployment needs only api + web + postgres. Set it to false and run `python -m promptsuite.api.worker`
    # to scale workers separately.
    embedded_worker: bool = True
    worker_poll_interval_s: float = Field(default=1.0, gt=0, le=60)
    worker_max_concurrent_runs: int = Field(default=2, ge=1, le=32)
    worker_stale_after_s: int = Field(default=120, ge=10)
    max_cases_per_run: int = Field(default=2000, ge=1)

    # Optional: OpenAI-compatible embeddings model for `semantic_similarity` with method "embedding".
    embeddings_model: str | None = None

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def secure_cookies(self) -> bool:
        return self.environment == "production" if self.cookie_secure is None else self.cookie_secure


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg,unused-ignore]
