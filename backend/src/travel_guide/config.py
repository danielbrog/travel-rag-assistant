"""App settings, read once from environment variables (and backend/.env when run locally).

This is the only module that reads the environment: every other module calls get_settings().
Secrets (Anthropic API key, access code, database URL) are plain environment variables here; in
Lambda they are filled from SSM Parameter Store.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]

# backend/src/travel_guide/config.py -> the repository root. An install with fewer folders above
# it (such as the Lambda image, where ingest never runs) falls back to the current folder.
_HERE = Path(__file__).resolve()
_REPO_ROOT = _HERE.parents[3] if len(_HERE.parents) > 3 else Path.cwd()


class Settings(BaseSettings):
    # extra="ignore": a .env holding keys for later features must not fail validation.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    log_level: LogLevel = "INFO"  # env: LOG_LEVEL

    # env: DATABASE_URL. Default: the local Docker database (backend/docker-compose.yml).
    # For migrate and ingest against Neon, use its direct URL; the deployed app gets the
    # pooled URL from SSM (ADR 0010). Never log it.
    database_url: str = "postgresql://travel@127.0.0.1:5432/travel"

    # env: DATA_DIR. Where ingest keeps the dump (raw/) and its outputs (processed/).
    # Default: the repo's data/ folder; only meaningful in a source checkout (ingest is local).
    data_dir: Path = _REPO_ROOT / "data"

    # env: FASTEMBED_CACHE_PATH (the name fastembed itself reads). Where the embedding model is
    # downloaded (about 90 MB). Default: DATA_DIR/models.
    fastembed_cache_path: Path = Field(default_factory=lambda data: data["data_dir"] / "models")

    # The answer route (ADR 0015). It answers 503 until both secrets below are set. In Lambda
    # they come from SSM; never log them.
    # env: ANTHROPIC_API_KEY. Read here and passed to the SDK explicitly.
    anthropic_api_key: SecretStr | None = None
    # env: ANSWER_MODEL. The Claude model that writes answers.
    answer_model: str = "claude-haiku-5-5"
    # env: ACCESS_CODE. Visitors send it in the X-Access-Code header. Published in the README:
    # it keeps bots out, it is not a security control (ADR 0008).
    access_code: SecretStr | None = None
    # env: DAILY_QUESTION_CAP. Questions answered per UTC day, across all visitors.
    daily_question_cap: int = Field(default=200, ge=0)

    @field_validator("anthropic_api_key", "access_code", mode="before")
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        # An empty or blank variable means "not set", so the route stays closed.
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_case(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("data_dir", "fastembed_cache_path")
    @classmethod
    def _absolute(cls, value: Path) -> Path:
        # A relative path is resolved against the current directory, once, here.
        return value.expanduser().resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()
