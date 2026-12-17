"""Bounded thread-safe in-memory TTL cache for ANIMATRIX backend services."""

from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from typing import Any


def build_cache_key(prefix: str, **params: Any) -> str:
    """Create a deterministic cache key from a namespace prefix and keyword parameters."""
    serialized = json.dumps(params, sort_keys=True, separators=(",", ":"), default=str)
    return f"{prefix}:{serialized}"


class TTLCache:
    """Thread-safe in-memory cache with time-to-live expiration and LRU capacity limit."""

    def __init__(self, default_ttl_seconds: int = 300, max_entries: int = 256) -> None:
        if default_ttl_seconds < 1:
            raise ValueError("default_ttl_seconds must be at least 1.")
        if max_entries < 1:
            raise ValueError("max_entries must be at least 1.")

        self.default_ttl_seconds = default_ttl_seconds
        self.max_entries = max_entries
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()

    def _purge_expired_locked(self, now: float) -> None:
        expired_keys = [key for key, (expires_at, _) in self._store.items() if expires_at <= now]
        for key in expired_keys:
            del self._store[key]

    def get(self, key: str) -> Any | None:
        """Return a cached value if present and unexpired, otherwise None."""
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None

            expires_at, value = entry
            if expires_at <= now:
                del self._store[key]
                return None

            self._store.move_to_end(key)
            return value

    def set(self, key: str, value: Any, ttl_seconds: int | None = None) -> None:
        """Store a value under `key` with an optional custom TTL and enforce max capacity."""
        ttl = self.default_ttl_seconds if ttl_seconds is None else ttl_seconds
        if ttl < 1:
            raise ValueError("ttl_seconds must be at least 1.")

        now = time.monotonic()
        expires_at = now + ttl

        with self._lock:
            self._purge_expired_locked(now)

            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = (expires_at, value)

            while len(self._store) > self.max_entries:
                self._store.popitem(last=False)

    def delete(self, key: str) -> bool:
        """Remove a single entry if present and return whether it existed."""
        with self._lock:
            if key in self._store:
                del self._store[key]
                return True
            return False

    def clear(self) -> None:
        """Remove all entries from the cache."""
        with self._lock:
            self._store.clear()

    def size(self) -> int:
        """Return the number of active, non-expired cache entries."""
        now = time.monotonic()
        with self._lock:
            self._purge_expired_locked(now)
            return len(self._store)
