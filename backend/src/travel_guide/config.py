"""App settings, read once from environment variables (and backend/.env when run locally).

This is the only module that reads the environment: every other module calls get_settings().
Locally, secrets (Anthropic API key, database URL) are plain environment variables. On Lambda there
is no Anthropic key: the app signs in with its AWS identity (federation ids below), and the pooled
Neon URL is read from SSM Parameter Store on first use by the answer route, not here: this module
reads settings only and makes no network calls.
"""

from dataclasses import dataclass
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


@dataclass(frozen=True)
class Federation:
    """The Claude console ids for signing in with the Lambda's AWS identity. Not secrets: they
    are useless without a token for the Lambda's role."""

    rule_id: str
    organization_id: str
    service_account_id: str | None = None
    workspace_id: str | None = None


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

    # Deployed app only. env: DATABASE_URL_PARAMETER, the name of the SSM SecureString holding the
    # pooled Neon URL; when set, the answer route reads it instead of DATABASE_URL, and the app
    # serves no API docs or schema. The CLIs (migrate, ingest, eval) always use DATABASE_URL.
    # env: AWS_REGION, set by Lambda itself.
    database_url_parameter: str | None = None
    aws_region: str | None = None
    # Deployed app only: Claude sign-in by workload identity federation, under the SDK's own env
    # names. Rule and organization ids are both needed; with them set, any API key is ignored.
    anthropic_federation_rule_id: str | None = None
    anthropic_organization_id: str | None = None
    anthropic_service_account_id: str | None = None
    anthropic_workspace_id: str | None = None  # set it: the rule maps to one workspace
    # Deployed app only, set by Lambda itself: its metadata endpoint's address and this copy's
    # token, for the zone ID that POST /api/warm logs. Leave them out elsewhere; never log the
    # token.
    aws_lambda_metadata_api: str | None = None
    aws_lambda_metadata_token: SecretStr | None = None

    @property
    def claude_federation(self) -> Federation | None:
        """The federation ids, or None unless both required ones are set (half-set = unset)."""
        if not (self.anthropic_federation_rule_id and self.anthropic_organization_id):
            return None
        return Federation(
            self.anthropic_federation_rule_id,
            self.anthropic_organization_id,
            self.anthropic_service_account_id,
            self.anthropic_workspace_id,
        )

    def half_set_federation(self) -> list[str]:
        """The missing required federation id when only one of the two is set, else []."""
        federation = {
            "ANTHROPIC_FEDERATION_RULE_ID": self.anthropic_federation_rule_id,
            "ANTHROPIC_ORGANIZATION_ID": self.anthropic_organization_id,
        }
        if not any(federation.values()):
            return []
        return [name for name, value in federation.items() if not value]

    def missing_for_answers(self) -> list[str]:
        """Names (never values) of the variables the answer route still needs."""
        missing = [] if self.access_code else ["ACCESS_CODE"]
        if self.claude_federation is None and self.anthropic_api_key is None:
            missing += self.half_set_federation() or [
                "ANTHROPIC_API_KEY or ANTHROPIC_FEDERATION_RULE_ID"
            ]
        uses_aws = self.claude_federation is not None or self.database_url_parameter
        if uses_aws and not self.aws_region:
            missing.append("AWS_REGION")
        return missing

    @field_validator(
        "anthropic_api_key",
        "access_code",
        "database_url_parameter",
        "aws_region",
        "anthropic_federation_rule_id",
        "anthropic_organization_id",
        "anthropic_service_account_id",
        "anthropic_workspace_id",
        "aws_lambda_metadata_api",
        "aws_lambda_metadata_token",
        mode="before",
    )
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
