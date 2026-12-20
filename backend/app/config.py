"""Settings from environment variables. Defaults are safe for local use; production must be configured explicitly."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _e(k: str, d: str = "") -> str:
    return os.environ.get(k, d)


@dataclass(frozen=True)
class Settings:
    env: str = field(default_factory=lambda: _e("WINTERGRID_ENV", "production"))          # local | test | production
    auth_mode: str = field(default_factory=lambda: _e("WINTERGRID_AUTH_MODE", "cognito"))  # cognito | dev
    region: str = field(default_factory=lambda: _e("AWS_REGION", "ap-south-1"))
    table: str = field(default_factory=lambda: _e("WINTERGRID_TABLE", "wintergrid-local"))
    dynamodb_endpoint: str = field(default_factory=lambda: _e("DYNAMODB_ENDPOINT"))
    bucket: str = field(default_factory=lambda: _e("WINTERGRID_BUCKET"))                   # empty → local folder
    blob_dir: str = field(default_factory=lambda: _e("WINTERGRID_BLOB_DIR", str(ROOT / ".local/blobs")))
    event_bus: str = field(default_factory=lambda: _e("WINTERGRID_EVENT_BUS"))             # empty → local dispatcher
    sns_topic: str = field(default_factory=lambda: _e("WINTERGRID_SNS_TOPIC"))             # empty → in-app only
    cognito_issuer: str = field(default_factory=lambda: _e("COGNITO_ISSUER"))
    cognito_client_id: str = field(default_factory=lambda: _e("COGNITO_CLIENT_ID"))
    dev_secret_file: str = field(default_factory=lambda: _e("WINTERGRID_DEV_SECRET_FILE", str(ROOT / ".local/dev_jwt_secret")))
    cors_origins: tuple = field(default_factory=lambda: tuple(o for o in _e("WINTERGRID_CORS_ORIGINS", "").split(",") if o))
    resources: tuple = field(default_factory=lambda: tuple(_e("WINTERGRID_RESOURCES", "blankets,food_packages,warm_clothing").split(",")))
    reservation_ttl_min: int = field(default_factory=lambda: int(_e("WINTERGRID_RESERVATION_TTL_MIN", "30")))
    rate_per_minute: int = field(default_factory=lambda: int(_e("WINTERGRID_RATE_PER_MINUTE", "600")))   # per token and process; 0 = off
    max_body_bytes: int = 256_000
    job_max_attempts: int = 3
    job_lease_s: int = field(default_factory=lambda: int(_e("WINTERGRID_JOB_LEASE_S", "900")))
    plan_max_age_h: int = 24
    stuck_after_s: int = 120
    # Copilot. Without a provider it answers by rules. A key is never stored in this object.
    ai_provider: str = field(default_factory=lambda: _e("WINTERGRID_AI_PROVIDER"))         # empty | gemini | bedrock
    ai_model: str = field(default_factory=lambda: _e("WINTERGRID_AI_MODEL"))               # empty = default of the provider
    ai_region: str = field(default_factory=lambda: _e("WINTERGRID_AI_REGION"))             # Bedrock only; empty = AWS_REGION
    ai_timeout_s: float = field(default_factory=lambda: float(_e("WINTERGRID_AI_TIMEOUT_S", "22")))    # whole answer; API Gateway gives up after 30 s
    ai_max_rounds: int = field(default_factory=lambda: int(_e("WINTERGRID_AI_MAX_ROUNDS", "4")))
    ai_max_tools: int = field(default_factory=lambda: int(_e("WINTERGRID_AI_MAX_TOOLS", "6")))
    ai_max_tokens: int = field(default_factory=lambda: int(_e("WINTERGRID_AI_MAX_TOKENS", "1500")))
    ai_daily_limit: int = field(default_factory=lambda: int(_e("WINTERGRID_AI_DAILY_LIMIT", "200")))   # model answers per user and day

    def __post_init__(self):
        if self.env not in ("local", "test", "production"):
            raise RuntimeError("WINTERGRID_ENV must be local, test or production")
        if self.auth_mode not in ("cognito", "dev"):
            raise RuntimeError("WINTERGRID_AUTH_MODE must be cognito or dev")
        on_aws = bool(_e("AWS_LAMBDA_FUNCTION_NAME") or _e("AWS_EXECUTION_ENV"))
        if self.auth_mode == "dev" and (self.env == "production" or on_aws):
            raise RuntimeError("development authentication cannot run in production or on AWS")
        if self.ai_provider not in ("", "gemini", "bedrock"):
            raise RuntimeError("WINTERGRID_AI_PROVIDER must be empty, gemini or bedrock")
        if not 5 <= self.ai_timeout_s <= 26:
            raise RuntimeError("WINTERGRID_AI_TIMEOUT_S must be between 5 and 26")
        if "*" in self.cors_origins:
            raise RuntimeError("wildcard CORS origins are not allowed")
        if self.env == "production" and self.auth_mode == "cognito" and not (self.cognito_issuer and self.cognito_client_id):
            raise RuntimeError("COGNITO_ISSUER and COGNITO_CLIENT_ID are required in production")
