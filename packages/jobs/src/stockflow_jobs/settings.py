"""Configuration that the API and the workers must agree on (``STOCKFLOW_*`` variables)."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class JobSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="STOCKFLOW_")

    data_dir: Path = Path("data")
    #: Set: runs go through Celery to separate workers, and charts are cached.
    #: Not set: the API executes runs in its own process pool and needs no other service.
    redis_url: str | None = None
    workers: int = Field(default=max(1, min(4, (os.cpu_count() or 2) - 1)), ge=1, le=64)
    run_timeout_seconds: float = Field(default=600, gt=0)
