"""Configuration of the API; the variables shared with the workers are in ``JobSettings``."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field

from stockflow_jobs import JobSettings


class Settings(JobSettings):
    examples_dir: Path | None = Path("examples")
    host: str = "127.0.0.1"
    port: int = 8000
    max_queued_runs: int = Field(default=50, ge=1)
    max_upload_bytes: int = Field(default=10_000_000, ge=1000)
    cache_seconds: int = Field(default=86_400, ge=1)
    cors_origins: list[str] = Field(default=[])
    #: Names with dots under which the platform is reached; addresses and local names always work.
    allowed_hosts: list[str] = Field(default=[])


@lru_cache
def get_settings() -> Settings:
    return Settings()
