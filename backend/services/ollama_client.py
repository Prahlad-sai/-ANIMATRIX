"""Local Ollama REST API client with concurrency guard and typed error handling."""

from __future__ import annotations

import os
import threading
from typing import Any

import requests

DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL = "llama3.2:3b"


class OllamaError(Exception):
    """Base exception for local Ollama client failures."""

    def __init__(
        self,
        message: str,
        code: str = "OLLAMA_ERROR",
        status_code: int = 502,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


class OllamaValidationError(OllamaError):
    """Raised when inputs passed to OllamaClient fail validation."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="VALIDATION_ERROR", status_code=400)


class OllamaUnavailableError(OllamaError):
    """Raised when the local Ollama service cannot be reached."""

    def __init__(
        self,
        message: str = "Local AI service (Ollama) is currently unavailable. Please ensure Ollama is running.",
    ) -> None:
        super().__init__(message, code="OLLAMA_UNAVAILABLE", status_code=503)


class OllamaModelNotFoundError(OllamaError):
    """Raised when the configured Ollama model is not installed locally."""

    def __init__(
        self,
        message: str = "The configured local AI model is not installed in Ollama.",
    ) -> None:
        super().__init__(message, code="MODEL_NOT_FOUND", status_code=503)


class OllamaTimeoutError(OllamaError):
    """Raised when Ollama exceeds the configured request timeout."""

    def __init__(
        self,
        message: str = "Local AI response timed out. Try a shorter question or smaller model.",
    ) -> None:
        super().__init__(message, code="OLLAMA_TIMEOUT", status_code=504)


class OllamaBusyError(OllamaError):
    """Raised when too many local AI inference requests run concurrently."""

    def __init__(
        self,
        message: str = "ANIMAI is currently processing another request. Please wait a moment and try again.",
    ) -> None:
        super().__init__(message, code="OLLAMA_BUSY", status_code=429)


class OllamaUpstreamError(OllamaError):
    """Raised when Ollama returns an unexpected HTTP error or malformed payload."""

    def __init__(
        self,
        message: str = "Local AI returned an unexpected response.",
        code: str = "OLLAMA_ERROR",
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


class OllamaClient:
    """HTTP client for Ollama /api/tags and /api/chat without external AI services."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        timeout_seconds: int | None = None,
        max_tokens: int | None = None,
        max_concurrent: int = 1,
        session: requests.Session | None = None,
    ) -> None:
        self._base_url = (
            (base_url or os.getenv("OLLAMA_BASE_URL") or DEFAULT_OLLAMA_BASE_URL)
            .strip()
            .rstrip("/")
        )
        self.model = (model or os.getenv("OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL).strip()
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None and timeout_seconds >= 1
            else _env_int("OLLAMA_TIMEOUT_SECONDS", default=90, minimum=5)
        )
        self.max_tokens = (
            max_tokens
            if max_tokens is not None and max_tokens >= 32
            else _env_int("OLLAMA_MAX_TOKENS", default=512, minimum=32)
        )
        self._semaphore = threading.BoundedSemaphore(value=max(1, max_concurrent))
        self._session = session or requests.Session()
        self._session.headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "ANIMATRIX-Backend/0.4",
            }
        )

    def _model_matches(self, installed_names: list[str], target_model: str) -> bool:
        if target_model in installed_names:
            return True
        if ":" not in target_model and f"{target_model}:latest" in installed_names:
            return True
        return False

    def list_models(self) -> list[str]:
        """Fetch installed local model names from GET /api/tags."""
        url = f"{self._base_url}/api/tags"
        tags_timeout = min(self.timeout_seconds, 10)

        try:
            response = self._session.get(url, timeout=tags_timeout)
        except requests.Timeout as exc:
            raise OllamaTimeoutError("Timed out while checking local Ollama availability.") from exc
        except requests.RequestException as exc:
            raise OllamaUnavailableError() from exc

        try:
            body = response.json()
        except ValueError as exc:
            raise OllamaUpstreamError(
                "Local AI returned an invalid non-JSON response from model check.",
                code="OLLAMA_INVALID_RESPONSE",
            ) from exc

        if not response.ok:
            raise OllamaUpstreamError(
                f"Local AI model check failed (HTTP {response.status_code}).",
                status_code=502,
            )

        if not isinstance(body, dict) or not isinstance(body.get("models"), list):
            raise OllamaUpstreamError(
                "Local AI returned an unexpected model list structure.",
                code="OLLAMA_INVALID_RESPONSE",
            )

        names: list[str] = []
        for entry in body["models"]:
            if isinstance(entry, dict):
                name = entry.get("name")
                if isinstance(name, str) and name.strip():
                    names.append(name.strip())
        return names

    def get_status(self) -> dict[str, Any]:
        """Return safe local Ollama availability and model readiness status."""
        try:
            models = self.list_models()
        except OllamaError as exc:
            return {
                "available": False,
                "modelConfigured": self.model,
                "modelAvailable": False,
                "installedModelsCount": 0,
                "message": exc.message,
            }

        model_ready = self._model_matches(models, self.model)
        return {
            "available": True,
            "modelConfigured": self.model,
            "modelAvailable": model_ready,
            "installedModelsCount": len(models),
            "message": (
                "Local Ollama service and configured model are ready."
                if model_ready
                else f"Ollama is running, but configured model '{self.model}' was not found locally."
            ),
        }

    def chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send a non-streaming multi-turn chat request to POST /api/chat."""
        if not isinstance(messages, list) or not messages:
            raise OllamaValidationError("At least one chat message is required.")

        target_model = (model or self.model).strip()
        if not target_model:
            raise OllamaValidationError("A valid Ollama model name must be configured.")

        acquired = self._semaphore.acquire(blocking=False)
        if not acquired:
            raise OllamaBusyError()

        try:
            merged_options: dict[str, Any] = {
                "temperature": 0.6,
                "num_predict": self.max_tokens,
            }
            if isinstance(options, dict):
                merged_options.update(options)

            payload = {
                "model": target_model,
                "messages": messages,
                "stream": False,
                "keep_alive": "5m",
                "options": merged_options,
            }

            try:
                response = self._session.post(
                    f"{self._base_url}/api/chat",
                    json=payload,
                    timeout=self.timeout_seconds,
                )
            except requests.Timeout as exc:
                raise OllamaTimeoutError() from exc
            except requests.RequestException as exc:
                raise OllamaUnavailableError() from exc

            try:
                body = response.json()
            except ValueError as exc:
                raise OllamaUpstreamError(
                    "Local AI returned an invalid non-JSON chat response.",
                    code="OLLAMA_INVALID_RESPONSE",
                ) from exc

            if not isinstance(body, dict):
                raise OllamaUpstreamError(
                    "Local AI returned an unexpected response structure.",
                    code="OLLAMA_INVALID_RESPONSE",
                )

            raw_error = body.get("error")
            if response.status_code == 404 or (
                isinstance(raw_error, str) and "not found" in raw_error.lower()
            ):
                raise OllamaModelNotFoundError(
                    f"Configured local AI model '{target_model}' was not found in Ollama."
                )

            if response.status_code == 400:
                raise OllamaValidationError("Local AI rejected the chat request format.")

            if not response.ok or (isinstance(raw_error, str) and raw_error.strip()):
                raise OllamaUpstreamError(
                    "Local AI failed to generate a response.",
                    status_code=502,
                )

            message_obj = body.get("message")
            if not isinstance(message_obj, dict):
                raise OllamaUpstreamError(
                    "Local AI response did not include a message object.",
                    code="OLLAMA_INVALID_RESPONSE",
                )

            reply_text = message_obj.get("content")
            if not isinstance(reply_text, str) or not reply_text.strip():
                raise OllamaUpstreamError(
                    "Local AI returned an empty response.",
                    code="OLLAMA_INVALID_RESPONSE",
                )

            return {
                "reply": reply_text.strip(),
                "model": str(body.get("model") or target_model),
                "doneReason": str(body.get("done_reason") or "stop"),
            }
        finally:
            self._semaphore.release()
