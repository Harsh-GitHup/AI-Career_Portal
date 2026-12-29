"""Resilient Redis cache backend with automatic LocMemCache fallback."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from django.core.cache.backends.base import DEFAULT_TIMEOUT
from django.core.cache.backends.locmem import LocMemCache
from django.core.cache.backends.redis import RedisCache
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

_WARN_INTERVAL_SECONDS = 60.0
_FALLBACK_COOLDOWN_SECONDS = 30.0
_warn_lock = threading.Lock()
_last_warn_time: float | None = None


def _log_fallback_warning(operation: str, exc: Exception) -> None:
    """Log Redis cache fallback warnings at most once per 60 seconds."""
    global _last_warn_time
    now = time.monotonic()
    with _warn_lock:
        if (
            _last_warn_time is not None
            and now - _last_warn_time < _WARN_INTERVAL_SECONDS
        ):
            return
        _last_warn_time = now
    logger.warning(
        "Redis cache %s failed (%s); falling back to LocMemCache.",
        operation,
        type(exc).__name__,
    )


class ResilientRedisCache(RedisCache):
    """RedisCache that falls back transparently to LocMemCache on connection errors."""

    def __init__(self, server: Any, params: dict[str, Any]) -> None:
        clean_params = dict(params)
        options = dict(clean_params.get("OPTIONS") or {})
        fallback_location = options.pop("fallback_location", "careerai-redis-fallback")
        if options:
            clean_params["OPTIONS"] = options
        else:
            clean_params.pop("OPTIONS", None)
        super().__init__(server, clean_params)

        fallback_params = {k: v for k, v in clean_params.items() if k != "OPTIONS"}
        self._fallback = LocMemCache(fallback_location, fallback_params)
        self._fallback_lock = threading.Lock()
        self._fallback_until: float | None = None

    def _in_fallback_cooldown(self) -> bool:
        with self._fallback_lock:
            return (
                self._fallback_until is not None
                and time.monotonic() < self._fallback_until
            )

    def _enter_fallback(self, operation: str, exc: Exception) -> None:
        with self._fallback_lock:
            self._fallback_until = time.monotonic() + _FALLBACK_COOLDOWN_SECONDS
        _log_fallback_warning(operation, exc)

    def _execute(
        self,
        operation: str,
        primary_fn: Any,
        fallback_fn: Any,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        if self._in_fallback_cooldown():
            return fallback_fn(*args, **kwargs)
        try:
            return primary_fn(*args, **kwargs)
        except (RedisError, OSError) as exc:
            self._enter_fallback(operation, exc)
            return fallback_fn(*args, **kwargs)

    def get(self, key: str, default: Any = None, version: int | None = None) -> Any:
        return self._execute(
            "get",
            super().get,
            self._fallback.get,
            key,
            default=default,
            version=version,
        )

    def set(
        self,
        key: str,
        value: Any,
        timeout: Any = DEFAULT_TIMEOUT,
        version: int | None = None,
    ) -> None:
        return self._execute(
            "set",
            super().set,
            self._fallback.set,
            key,
            value,
            timeout=timeout,
            version=version,
        )

    def add(
        self,
        key: str,
        value: Any,
        timeout: Any = DEFAULT_TIMEOUT,
        version: int | None = None,
    ) -> bool:
        return self._execute(
            "add",
            super().add,
            self._fallback.add,
            key,
            value,
            timeout=timeout,
            version=version,
        )

    def delete(self, key: str, version: int | None = None) -> bool:
        return self._execute(
            "delete", super().delete, self._fallback.delete, key, version=version
        )

    def get_many(self, keys: Any, version: int | None = None) -> dict[str, Any]:
        return self._execute(
            "get_many", super().get_many, self._fallback.get_many, keys, version=version
        )

    def set_many(
        self,
        data: dict[str, Any],
        timeout: Any = DEFAULT_TIMEOUT,
        version: int | None = None,
    ) -> list[str]:
        return self._execute(
            "set_many",
            super().set_many,
            self._fallback.set_many,
            data,
            timeout=timeout,
            version=version,
        )

    def delete_many(self, keys: Any, version: int | None = None) -> None:
        return self._execute(
            "delete_many",
            super().delete_many,
            self._fallback.delete_many,
            keys,
            version=version,
        )

    def touch(
        self,
        key: str,
        timeout: Any = DEFAULT_TIMEOUT,
        version: int | None = None,
    ) -> bool:
        return self._execute(
            "touch",
            super().touch,
            self._fallback.touch,
            key,
            timeout=timeout,
            version=version,
        )

    def incr(self, key: str, delta: int = 1, version: int | None = None) -> int:
        return self._execute(
            "incr", super().incr, self._fallback.incr, key, delta=delta, version=version
        )

    def decr(self, key: str, delta: int = 1, version: int | None = None) -> int:
        return self._execute(
            "decr", super().decr, self._fallback.decr, key, delta=delta, version=version
        )

    def has_key(self, key: str, version: int | None = None) -> bool:
        return self._execute(
            "has_key", super().has_key, self._fallback.has_key, key, version=version
        )

    def clear(self) -> None:
        return self._execute("clear", super().clear, self._fallback.clear)
