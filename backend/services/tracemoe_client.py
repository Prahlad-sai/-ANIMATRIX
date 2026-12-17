"""Official trace.moe API client with timeout, rate-limit, and safe error handling."""

from __future__ import annotations

import os
import threading
import time
from typing import Any

import requests

DEFAULT_TRACE_MOE_URL = "https://api.trace.moe/search"

_MIME_TO_SAFE_FILENAME = {
    "image/jpeg": "frame.jpg",
    "image/png": "frame.png",
    "image/webp": "frame.webp",
}


class TraceMoeError(Exception):
    """Base exception for trace.moe client failures."""

    def __init__(
        self,
        message: str,
        code: str = "TRACE_MOE_ERROR",
        status_code: int = 502,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.retry_after = retry_after


class TraceMoeValidationError(TraceMoeError):
    """Raised when an upload payload or query parameter is invalid."""

    def __init__(
        self,
        message: str,
        code: str = "VALIDATION_ERROR",
        status_code: int = 400,
    ) -> None:
        super().__init__(message, code=code, status_code=status_code)


class TraceMoeNotFoundError(TraceMoeError):
    """Raised when the trace.moe endpoint cannot be found."""

    def __init__(self, message: str = "Screenshot identification endpoint was not found.") -> None:
        super().__init__(message, code="NOT_FOUND", status_code=404)


class TraceMoeRateLimitError(TraceMoeError):
    """Raised when trace.moe rate limits or quotas are exceeded."""

    def __init__(
        self,
        message: str = "Screenshot identification rate limit exceeded. Please try again shortly.",
        code: str = "RATE_LIMITED",
        status_code: int = 429,
        retry_after: int | None = 60,
    ) -> None:
        super().__init__(
            message,
            code=code,
            status_code=status_code,
            retry_after=retry_after,
        )


class TraceMoeUpstreamError(TraceMoeError):
    """Raised when trace.moe is unreachable, times out, or returns an unexpected error."""

    def __init__(
        self,
        message: str,
        code: str = "UPSTREAM_ERROR",
        status_code: int = 502,
    ) -> None:
        super().__init__(message, code=code, status_code=status_code)


def _parse_optional_int(raw: str | None) -> int | None:
    if raw is None:
        return None
    try:
        return int(raw.strip())
    except ValueError:
        return None


class TraceMoeClient:
    """Reusable HTTP client for https://api.trace.moe/search."""

    def __init__(
        self,
        api_url: str | None = None,
        timeout_seconds: int | None = None,
        api_key: str | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.api_url = (
            api_url or os.getenv("TRACE_MOE_API_URL") or DEFAULT_TRACE_MOE_URL
        ).strip()
        if timeout_seconds is not None and timeout_seconds >= 1:
            self.timeout_seconds = timeout_seconds
        else:
            self.timeout_seconds = _parse_optional_int(os.getenv("TRACE_MOE_TIMEOUT_SECONDS")) or 20
        self._api_key = (
            api_key if api_key is not None else os.getenv("TRACE_MOE_API_KEY", "")
        ).strip()
        self._session = session or requests.Session()
        self._session.headers.update(
            {
                "Accept": "application/json",
                "User-Agent": "ANIMATRIX-Backend/0.3",
            }
        )
        self._rate_lock = threading.Lock()
        self._cooldown_until: float = 0.0

    def _check_cooldown(self) -> None:
        now = time.monotonic()
        with self._rate_lock:
            if self._cooldown_until > now:
                wait_seconds = max(1, int(self._cooldown_until - now) + 1)
                raise TraceMoeRateLimitError(
                    f"Screenshot identification is temporarily cooling down. Retry in {wait_seconds}s.",
                    retry_after=wait_seconds,
                )

    def _set_cooldown(self, retry_after: int) -> None:
        seconds = max(1, min(retry_after, 300))
        with self._rate_lock:
            self._cooldown_until = time.monotonic() + seconds

    def search_by_image(
        self,
        image_bytes: bytes,
        mime_type: str,
        cut_borders: bool = True,
        anilist_info: bool = True,
    ) -> dict[str, Any]:
        """Submit raw image bytes to trace.moe via multipart/form-data."""
        if not isinstance(image_bytes, (bytes, bytearray)) or not image_bytes:
            raise TraceMoeValidationError("Image payload is empty.", code="EMPTY_IMAGE")

        self._check_cooldown()

        safe_filename = _MIME_TO_SAFE_FILENAME.get(mime_type, "frame.jpg")
        params: dict[str, str] = {}
        if anilist_info:
            params["anilistInfo"] = "1"
        if cut_borders:
            params["cutBorders"] = "1"

        headers: dict[str, str] = {}
        if self._api_key:
            headers["x-trace-key"] = self._api_key

        files = {
            "image": (safe_filename, bytes(image_bytes), mime_type),
        }

        try:
            response = self._session.post(
                self.api_url,
                params=params,
                files=files,
                headers=headers,
                timeout=self.timeout_seconds,
            )
        except requests.Timeout as exc:
            raise TraceMoeUpstreamError(
                "Screenshot identification timed out while contacting trace.moe.",
                code="UPSTREAM_TIMEOUT",
                status_code=504,
            ) from exc
        except requests.RequestException as exc:
            raise TraceMoeUpstreamError(
                "Unable to connect to the trace.moe identification service.",
                code="UPSTREAM_UNAVAILABLE",
                status_code=503,
            ) from exc

        status = response.status_code

        if status == 413:
            raise TraceMoeValidationError(
                "Uploaded image exceeds trace.moe's maximum allowed size.",
                code="PAYLOAD_TOO_LARGE",
                status_code=413,
            )

        if status == 429:
            retry_after = _parse_optional_int(response.headers.get("Retry-After")) or 60
            self._set_cooldown(retry_after)
            raise TraceMoeRateLimitError(
                f"trace.moe rate limit exceeded. Please retry in {retry_after}s.",
                code="RATE_LIMITED",
                status_code=429,
                retry_after=retry_after,
            )

        if status == 402:
            self._set_cooldown(60)
            raise TraceMoeRateLimitError(
                "trace.moe search quota or concurrency limit has been reached. Please try again later.",
                code="UPSTREAM_QUOTA_EXCEEDED",
                status_code=429,
                retry_after=60,
            )

        if status == 403:
            raise TraceMoeUpstreamError(
                "trace.moe rejected the identification request.",
                code="UPSTREAM_FORBIDDEN",
                status_code=502,
            )

        if status == 404:
            raise TraceMoeNotFoundError("trace.moe search endpoint was not found.")

        if status == 504:
            raise TraceMoeUpstreamError(
                "trace.moe timed out while searching video frames.",
                code="UPSTREAM_TIMEOUT",
                status_code=504,
            )

        if status in (500, 503):
            raise TraceMoeUpstreamError(
                "trace.moe is temporarily unavailable. Please try again shortly.",
                code="UPSTREAM_UNAVAILABLE",
                status_code=503,
            )

        try:
            body = response.json()
        except ValueError as exc:
            if status == 400:
                raise TraceMoeValidationError(
                    "trace.moe could not process the uploaded image.",
                    code="INVALID_IMAGE",
                    status_code=400,
                ) from exc
            raise TraceMoeUpstreamError(
                f"trace.moe returned an invalid non-JSON response (HTTP {status}).",
                code="UPSTREAM_INVALID_RESPONSE",
                status_code=502,
            ) from exc

        if not isinstance(body, dict):
            raise TraceMoeUpstreamError(
                "trace.moe returned an unexpected response structure.",
                code="UPSTREAM_INVALID_RESPONSE",
                status_code=502,
            )

        if status == 400:
            raise TraceMoeValidationError(
                "trace.moe could not decode the uploaded image.",
                code="INVALID_IMAGE",
                status_code=400,
            )

        if not response.ok:
            raise TraceMoeUpstreamError(
                f"trace.moe returned an unexpected error (HTTP {status}).",
                code="UPSTREAM_HTTP_ERROR",
                status_code=502,
            )

        upstream_error = body.get("error")
        if isinstance(upstream_error, str) and upstream_error.strip():
            raise TraceMoeUpstreamError(
                "trace.moe reported an error while analyzing the screenshot.",
                code="TRACE_MOE_ERROR",
                status_code=502,
            )

        results = body.get("result")
        if not isinstance(results, list):
            raise TraceMoeUpstreamError(
                "trace.moe response did not include a valid result list.",
                code="UPSTREAM_INVALID_RESPONSE",
                status_code=502,
            )

        return body
