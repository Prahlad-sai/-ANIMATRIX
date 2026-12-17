"""Google Gemini Developer API REST client (generateContent) without external SDKs."""

from __future__ import annotations

import os
import time
from typing import Any, Callable

import requests

DEFAULT_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
_MAX_INLINE_RETRY_WAIT = 5.0


class GeminiError(Exception):
    """Base exception for Gemini API client failures."""

    def __init__(
        self,
        message: str,
        code: str = "GEMINI_ERROR",
        status_code: int = 502,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.retry_after = retry_after


class GeminiValidationError(GeminiError):
    """Raised when caller inputs fail validation or Gemini returns HTTP 400."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="VALIDATION_ERROR", status_code=400)


class GeminiConfigError(GeminiError):
    """Raised when GEMINI_API_KEY is missing from server configuration."""

    def __init__(
        self,
        message: str = "Gemini AI is not configured on the server. Set GEMINI_API_KEY in .env to enable ANIMAI.",
    ) -> None:
        super().__init__(message, code="GEMINI_NOT_CONFIGURED", status_code=503)


class GeminiAuthError(GeminiError):
    """Raised when Gemini rejects server credentials (HTTP 401/403)."""

    def __init__(
        self,
        message: str = "Gemini API credentials were rejected. Check the server GEMINI_API_KEY configuration.",
        code: str = "GEMINI_AUTH_ERROR",
    ) -> None:
        super().__init__(message, code=code, status_code=502)


class GeminiModelNotFoundError(GeminiError):
    """Raised when the configured Gemini model is unavailable (HTTP 404)."""

    def __init__(self, message: str = "Configured Gemini model was not found.") -> None:
        super().__init__(message, code="GEMINI_MODEL_NOT_FOUND", status_code=503)


class GeminiRateLimitError(GeminiError):
    """Raised when Gemini quota or rate limits are exceeded (HTTP 429)."""

    def __init__(
        self,
        message: str = "Gemini API rate limit or quota reached. Please try again shortly.",
        retry_after: int | None = None,
    ) -> None:
        super().__init__(
            message,
            code="RATE_LIMITED",
            status_code=429,
            retry_after=retry_after,
        )


class GeminiUnavailableError(GeminiError):
    """Raised when Gemini cannot be reached or is temporarily overloaded (503)."""

    def __init__(
        self,
        message: str = "Gemini API is temporarily unavailable. Please try again shortly.",
        code: str = "GEMINI_UNAVAILABLE",
        status_code: int = 503,
    ) -> None:
        super().__init__(message, code=code, status_code=status_code)


class GeminiTimeoutError(GeminiError):
    """Raised when the Gemini API request exceeds the configured timeout."""

    def __init__(
        self,
        message: str = "Gemini API timed out while generating a reply. Please try again.",
    ) -> None:
        super().__init__(message, code="GEMINI_TIMEOUT", status_code=504)


class GeminiUpstreamError(GeminiError):
    """Raised when Gemini returns an invalid JSON payload or empty/blocked candidates."""

    def __init__(
        self,
        message: str = "Gemini API returned an unexpected response.",
        code: str = "GEMINI_ERROR",
        status_code: int = 502,
    ) -> None:
        super().__init__(message, code=code, status_code=status_code)


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return value if value >= minimum else default


def _parse_retry_after(raw: str | None) -> int | None:
    if not raw:
        return None
    try:
        value = int(float(raw.strip()))
        return value if value >= 1 else None
    except ValueError:
        return None


class GeminiClient:
    """HTTP client for Google's Gemini Developer API (generateContent)."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: int | None = None,
        max_output_tokens: int | None = None,
        api_base_url: str | None = None,
        max_retries: int = 2,
        sleep_fn: Callable[[float], None] | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self._api_key = (
            api_key if api_key is not None else os.getenv("GEMINI_API_KEY", "")
        ).strip()
        self.model = (model or os.getenv("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL).strip()
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None and timeout_seconds >= 1
            else _env_int("GEMINI_TIMEOUT_SECONDS", default=60, minimum=5)
        )
        self.max_output_tokens = (
            max_output_tokens
            if max_output_tokens is not None and max_output_tokens >= 32
            else _env_int("GEMINI_MAX_OUTPUT_TOKENS", default=512, minimum=32)
        )
        self._api_base_url = (api_base_url or DEFAULT_GEMINI_API_BASE).strip().rstrip("/")
        self.max_retries = max(0, min(max_retries, 3))
        self._sleep = sleep_fn or time.sleep
        self._session = session or requests.Session()
        self._session.headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "ANIMATRIX-Backend/0.5",
            }
        )

    def _scrub_secret(self, text: str) -> str:
        if self._api_key and self._api_key in text:
            return text.replace(self._api_key, "[REDACTED]")
        return text

    def _build_endpoint(self, model_name: str) -> str:
        clean_model = model_name.strip().lstrip("/")
        if clean_model.startswith("models/"):
            clean_model = clean_model[len("models/") :]
        return f"{self._api_base_url}/{clean_model}:generateContent"

    def get_status(self) -> dict[str, Any]:
        """Return safe configuration readiness without calling the Gemini API."""
        configured = bool(self._api_key)
        ready = configured and bool(self.model)
        if not configured:
            message = "GEMINI_API_KEY is not configured on the server."
        elif not self.model:
            message = "GEMINI_MODEL is not configured on the server."
        else:
            message = f"Gemini API is configured for model '{self.model}'."

        return {
            "configured": configured,
            "ready": ready,
            "modelConfigured": self.model,
            "provider": "gemini",
            "message": message,
        }

    def _extract_reply_text(self, body: dict[str, Any]) -> tuple[str, str]:
        prompt_feedback = body.get("promptFeedback")
        block_reason = body.get("blockReason")
        if not block_reason and isinstance(prompt_feedback, dict):
            block_reason = prompt_feedback.get("blockReason")

        candidates = body.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            if isinstance(block_reason, str) and block_reason.strip():
                raise GeminiUpstreamError(
                    "Your prompt could not be processed due to Gemini safety filters. Please rephrase and try again.",
                    code="GEMINI_SAFETY_BLOCKED",
                    status_code=400,
                )
            raise GeminiUpstreamError(
                "Gemini API returned no response candidates.",
                code="GEMINI_EMPTY_RESPONSE",
                status_code=502,
            )

        first = candidates[0] if isinstance(candidates[0], dict) else {}
        finish_reason = str(first.get("finishReason") or "STOP")
        content = first.get("content")
        parts = content.get("parts") if isinstance(content, dict) else None

        text_chunks: list[str] = []
        if isinstance(parts, list):
            for part in parts:
                if isinstance(part, dict):
                    chunk = part.get("text")
                    if isinstance(chunk, str) and chunk:
                        text_chunks.append(chunk)

        reply = "".join(text_chunks).strip()
        if not reply:
            if finish_reason.upper() == "SAFETY":
                raise GeminiUpstreamError(
                    "Gemini withheld the response due to safety filters. Please try a different question.",
                    code="GEMINI_SAFETY_BLOCKED",
                    status_code=400,
                )
            raise GeminiUpstreamError(
                "Gemini API returned an empty response.",
                code="GEMINI_EMPTY_RESPONSE",
                status_code=502,
            )

        return (reply, finish_reason)

    def generate_content(
        self,
        contents: list[dict[str, Any]],
        system_instruction: str | None = None,
        model: str | None = None,
        generation_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send a multi-turn generateContent POST request to Gemini REST API."""
        if not self._api_key:
            raise GeminiConfigError()

        if not isinstance(contents, list) or not contents:
            raise GeminiValidationError("At least one conversation message is required.")

        target_model = (model or self.model).strip()
        if not target_model:
            raise GeminiConfigError("GEMINI_MODEL is not configured on the server.")

        merged_gen_config: dict[str, Any] = {
            "temperature": 0.6,
            "maxOutputTokens": self.max_output_tokens,
        }
        if isinstance(generation_config, dict):
            merged_gen_config.update(generation_config)

        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": merged_gen_config,
        }
        if isinstance(system_instruction, str) and system_instruction.strip():
            payload["systemInstruction"] = {
                "parts": [{"text": system_instruction.strip()}],
            }

        endpoint = self._build_endpoint(target_model)
        headers = {"x-goog-api-key": self._api_key}

        last_transient_error: GeminiError | None = None

        for attempt in range(self.max_retries + 1):
            try:
                response = self._session.post(
                    endpoint,
                    headers=headers,
                    json=payload,
                    timeout=self.timeout_seconds,
                )
            except requests.Timeout as exc:
                raise GeminiTimeoutError() from exc
            except requests.RequestException as exc:
                raise GeminiUnavailableError(
                    "Unable to reach the Gemini API. Please check your internet connection and try again.",
                    code="GEMINI_UNAVAILABLE",
                    status_code=503,
                ) from exc

            status = response.status_code

            if status in (429, 503):
                retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                if status == 429:
                    last_transient_error = GeminiRateLimitError(
                        "Gemini API quota or rate limit reached. Please wait a moment and try again.",
                        retry_after=retry_after,
                    )
                else:
                    last_transient_error = GeminiUnavailableError(
                        "Gemini API is temporarily overloaded. Please try again shortly.",
                        code="GEMINI_OVERLOADED",
                        status_code=503,
                    )

                if attempt < self.max_retries:
                    delay = float(retry_after) if retry_after is not None else float(2**attempt)
                    if delay <= _MAX_INLINE_RETRY_WAIT:
                        self._sleep(delay)
                        continue
                raise last_transient_error

            if status == 401:
                raise GeminiAuthError(
                    "Gemini API rejected the configured server API key.",
                    code="GEMINI_INVALID_KEY",
                )

            if status == 403:
                raise GeminiAuthError(
                    "Gemini API access was denied for the configured server API key.",
                    code="GEMINI_FORBIDDEN",
                )

            if status == 404:
                raise GeminiModelNotFoundError(
                    f"Configured Gemini model '{target_model}' was not found."
                )

            if status == 400:
                raise GeminiValidationError("Gemini API rejected the request format.")

            if status >= 500:
                raise GeminiUnavailableError(
                    "Gemini API encountered a temporary server error. Please try again shortly.",
                    code="GEMINI_SERVER_ERROR",
                    status_code=502,
                )

            try:
                body = response.json()
            except ValueError as exc:
                raise GeminiUpstreamError(
                    "Gemini API returned an invalid non-JSON response.",
                    code="GEMINI_INVALID_RESPONSE",
                    status_code=502,
                ) from exc

            if not isinstance(body, dict):
                raise GeminiUpstreamError(
                    "Gemini API returned an unexpected response structure.",
                    code="GEMINI_INVALID_RESPONSE",
                    status_code=502,
                )

            if not response.ok:
                raise GeminiUpstreamError(
                    self._scrub_secret(f"Gemini API returned HTTP {status}."),
                    code="GEMINI_HTTP_ERROR",
                    status_code=502,
                )

            reply_text, finish_reason = self._extract_reply_text(body)
            return {
                "reply": self._scrub_secret(reply_text),
                "model": target_model,
                "finishReason": finish_reason,
            }

        if last_transient_error is not None:
            raise last_transient_error
        raise GeminiUnavailableError()
