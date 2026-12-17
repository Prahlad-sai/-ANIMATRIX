"""Screenshot identification API blueprint backed by trace.moe and AniList."""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

from flask import Blueprint, current_app, jsonify, make_response, request

try:
    from backend.services import (
        AniListClient,
        IdentifyService,
        TraceMoeClient,
        TraceMoeError,
        TraceMoeValidationError,
    )
except ImportError:  # Allows running directly via `python backend/app.py`
    from services import (
        AniListClient,
        IdentifyService,
        TraceMoeClient,
        TraceMoeError,
        TraceMoeValidationError,
    )

identify_bp = Blueprint("identify", __name__, url_prefix="/api/identify")

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off"}


class SlidingWindowRateLimiter:
    """Bounded in-memory sliding-window per-IP rate limiter."""

    def __init__(
        self,
        max_requests: int = 5,
        window_seconds: int = 60,
        max_clients: int = 2048,
    ) -> None:
        self.max_requests = max(1, max_requests)
        self.window_seconds = max(1, window_seconds)
        self.max_clients = max(16, max_clients)
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune_stale_locked(self, cutoff: float) -> None:
        stale_keys = []
        for client_ip, timestamps in self._buckets.items():
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()
            if not timestamps:
                stale_keys.append(client_ip)
        for key in stale_keys:
            del self._buckets[key]

    def check_and_consume(self, client_key: str) -> tuple[bool, int]:
        """Record a request if under limit; return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - self.window_seconds

        with self._lock:
            self._prune_stale_locked(cutoff)

            bucket = self._buckets.get(client_key)
            if bucket is None:
                if len(self._buckets) >= self.max_clients:
                    # Evict the oldest tracked client entry when capacity is reached.
                    oldest_key = next(iter(self._buckets))
                    del self._buckets[oldest_key]
                bucket = deque()
                self._buckets[client_key] = bucket

            if len(bucket) >= self.max_requests:
                oldest_ts = bucket[0]
                retry_after = max(1, int((oldest_ts + self.window_seconds) - now) + 1)
                return (False, retry_after)

            bucket.append(now)
            return (True, 0)


def _get_rate_limiter() -> SlidingWindowRateLimiter:
    limiter = current_app.extensions.get("identify_rate_limiter")
    if isinstance(limiter, SlidingWindowRateLimiter):
        return limiter

    max_per_min = current_app.config.get("IDENTIFY_RATE_LIMIT_PER_MINUTE", 5)
    limiter = SlidingWindowRateLimiter(max_requests=max_per_min, window_seconds=60)
    current_app.extensions["identify_rate_limiter"] = limiter
    return limiter


def _get_identify_service() -> IdentifyService:
    service = current_app.extensions.get("identify_service")
    if isinstance(service, IdentifyService):
        return service

    tracemoe_client = current_app.extensions.get("tracemoe_client")
    if not isinstance(tracemoe_client, TraceMoeClient):
        tracemoe_client = TraceMoeClient(
            api_url=current_app.config.get("TRACE_MOE_API_URL"),
            timeout_seconds=current_app.config.get("TRACE_MOE_TIMEOUT_SECONDS", 20),
            api_key=current_app.config.get("TRACE_MOE_API_KEY", ""),
        )
        current_app.extensions["tracemoe_client"] = tracemoe_client

    anilist_client = current_app.extensions.get("anilist_client")
    if not isinstance(anilist_client, AniListClient):
        anilist_client = AniListClient(
            timeout_seconds=current_app.config.get("REQUEST_TIMEOUT_SECONDS", 10),
        )
        current_app.extensions["anilist_client"] = anilist_client

    service = IdentifyService(
        tracemoe_client=tracemoe_client,
        anilist_client=anilist_client,
        max_image_bytes=current_app.config.get("IDENTIFY_MAX_IMAGE_BYTES", 8 * 1024 * 1024),
        min_similarity=current_app.config.get("IDENTIFY_MIN_SIMILARITY", 0.87),
        allow_adult=current_app.config.get("IDENTIFY_ALLOW_ADULT", False),
    )
    current_app.extensions["identify_service"] = service
    return service


def _parse_cut_borders() -> bool:
    raw = request.form.get("cutBorders")
    if raw is None:
        raw = request.args.get("cutBorders")
    if raw is None or not raw.strip():
        return True
    normalized = raw.strip().lower()
    if normalized in _TRUTHY:
        return True
    if normalized in _FALSY:
        return False
    raise TraceMoeValidationError(
        "Parameter 'cutBorders' must be a boolean value (1/0 or true/false).",
        code="VALIDATION_ERROR",
        status_code=400,
    )


@identify_bp.errorhandler(TraceMoeError)
def handle_tracemoe_error(error: TraceMoeError):
    """Map trace.moe and validation errors to consistent JSON responses."""
    payload: dict[str, Any] = {
        "ok": False,
        "error": {
            "code": error.code,
            "message": error.message,
        },
    }
    if error.retry_after is not None:
        payload["error"]["retryAfter"] = error.retry_after

    response = make_response(jsonify(payload), error.status_code)
    if error.retry_after is not None:
        response.headers["Retry-After"] = str(error.retry_after)
    return response


@identify_bp.errorhandler(Exception)
def handle_unexpected_identify_error(error: Exception):
    """Return a safe JSON error response for unexpected identification failures."""
    current_app.logger.exception("Unhandled error in screenshot identification route.")
    return (
        jsonify(
            {
                "ok": False,
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "An unexpected server error occurred during screenshot identification.",
                },
            }
        ),
        500,
    )


@identify_bp.post("/frame")
def identify_frame():
    """Identify an anime scene from a multipart/form-data uploaded screenshot."""
    # Never trust arbitrary forwarded IP headers; use direct peer remote_addr.
    client_ip = request.remote_addr or "unknown"
    allowed, retry_after = _get_rate_limiter().check_and_consume(client_ip)
    if not allowed:
        response = make_response(
            jsonify(
                {
                    "ok": False,
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": f"Too many identification requests. Please retry in {retry_after}s.",
                        "retryAfter": retry_after,
                    },
                }
            ),
            429,
        )
        response.headers["Retry-After"] = str(retry_after)
        return response

    cut_borders = _parse_cut_borders()

    upload = request.files.get("image")
    if upload is None:
        raise TraceMoeValidationError(
            "An 'image' file field is required.",
            code="MISSING_IMAGE",
            status_code=400,
        )

    max_bytes = current_app.config.get("IDENTIFY_MAX_IMAGE_BYTES", 8 * 1024 * 1024)
    image_bytes = upload.stream.read(max_bytes + 1)

    if not image_bytes:
        raise TraceMoeValidationError(
            "Uploaded image file is empty.",
            code="EMPTY_IMAGE",
            status_code=400,
        )

    if len(image_bytes) > max_bytes:
        limit_mb = max(1, round(max_bytes / (1024 * 1024)))
        raise TraceMoeValidationError(
            f"Image exceeds the maximum allowed size of {limit_mb} MB.",
            code="PAYLOAD_TOO_LARGE",
            status_code=413,
        )

    service = _get_identify_service()
    result = service.identify_frame(
        image_bytes=image_bytes,
        declared_mime=upload.mimetype,
        cut_borders=cut_borders,
    )

    return (
        jsonify(
            {
                "ok": True,
                "data": {
                    "frameCount": result["frameCount"],
                    "matches": result["matches"],
                    "filteredAdultCount": result["filteredAdultCount"],
                },
                "meta": {
                    "source": "trace.moe",
                    "enrichedByAniList": result["enriched"],
                    "cutBorders": cut_borders,
                },
            }
        ),
        200,
    )
