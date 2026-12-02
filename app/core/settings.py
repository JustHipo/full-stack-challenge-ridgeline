"""File: app/core/settings.py

Service settings read from environment variables (prefix ``RQA_``) and an optional ``.env`` file.
Empty values count as unset, so ``.env.example`` can be copied as-is. Defaults run the sample locally on
Juan's setup (API 8000, mock stock API 8080, data under ``var/``).
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.logging import PROJECT_ROOT, traced

DATA_PACK = PROJECT_ROOT / "data-pack_platform"

# Reference time from approval_rules.md: Monday 2026-10-12 09:30 Central (CDT, UTC-05:00).
SAMPLE_NOW = "2026-10-12T09:30:00-05:00"


class Settings(BaseSettings):
    """All runtime configuration. Business rules are NOT here: they live in config/approval_rules.yaml."""

    model_config = SettingsConfigDict(
        env_prefix="RQA_", env_file=PROJECT_ROOT / ".env", env_ignore_empty=True, extra="ignore"
    )

    app_db_url: str = Field(default=f"sqlite:///{PROJECT_ROOT / 'var' / 'app.sqlite'}")
    reporting_export_dir: Path = Field(default=DATA_PACK / "reporting_db")
    reporting_db_path: Path = Field(default=PROJECT_ROOT / "var" / "reporting.sqlite")
    drafts_path: Path = Field(default=DATA_PACK / "draft_quotes.json")
    rules_path: Path = Field(default=PROJECT_ROOT / "config" / "approval_rules.yaml")
    outputs_dir: Path = Field(default=PROJECT_ROOT / "outputs")

    stock_api_url: str = Field(default="http://localhost:8080")
    stock_timeout_s: float = Field(default=2.0, gt=0)
    stock_max_attempts: int = Field(default=3, ge=1, le=10)
    stock_backoff_base_s: float = Field(default=0.25, ge=0)
    stock_backoff_max_s: float = Field(default=2.0, ge=0)
    stock_circuit_failure_threshold: int = Field(default=3, ge=1)
    stock_circuit_cooldown_s: float = Field(default=30.0, ge=0)

    # Processing clock (D-11). An ISO timestamp fixes "now"; the word "system" uses the real clock.
    now: str = Field(default=SAMPLE_NOW)
    log_level: str = Field(default="INFO")


@lru_cache
@traced("Reads settings from RQA_* environment variables and .env (cached)")
def get_settings() -> Settings:
    """Return the cached Settings instance."""
    return Settings()
