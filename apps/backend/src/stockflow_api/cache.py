"""Cache of rendered charts.

Drawing a PNG takes 0.1 to 0.5 seconds and happens one at a time, while results load in a few
milliseconds, so only charts are worth caching. A broken cache must never break a request.
"""

from __future__ import annotations

import logging
from typing import Protocol, cast

import redis

log = logging.getLogger(__name__)
_PREFIX = "stockflow:cache:"


class Cache(Protocol):
    def get(self, key: str) -> bytes | None: ...
    def set(self, key: str, value: bytes) -> None: ...


class NoCache:
    def get(self, key: str) -> bytes | None:
        return None

    def set(self, key: str, value: bytes) -> None:
        pass


class RedisCache:
    def __init__(self, client: redis.Redis, seconds: int) -> None:
        self._client = client
        self._seconds = seconds

    def get(self, key: str) -> bytes | None:
        try:
            return cast("bytes | None", self._client.get(_PREFIX + key))
        except redis.RedisError as error:
            log.warning("cache not readable: %s", error)
            return None

    def set(self, key: str, value: bytes) -> None:
        # Every entry expires: Redis may evict only keys with an expiry, never queued runs.
        try:
            self._client.set(_PREFIX + key, value, ex=self._seconds)
        except redis.RedisError as error:
            log.warning("cache not writable: %s", error)
