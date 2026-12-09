"""Model backends: Ollama, any OpenAI-compatible API, and a dry-run stub.

Uses ``urllib`` only. The v4 scripts imported ``requests`` at module level, so
they crashed on a fresh Termux install before printing anything.

Every backend implements::

    generate(prompt, system=None, max_tokens=1200, seed=None) -> str
    describe() -> dict

and raises :class:`LLMError` when the call fails.

Retries: a 408, 429, 5xx, timeout or connection error is tried up to three
times with jittered backoff. A refused call is not retried.

The OpenAI-compatible client works with Fireworks, Groq, OpenRouter, Cerebras,
Together and any other service that speaks ``POST /chat/completions``. Only the
base URL and model name change.
"""

from __future__ import annotations

import json
import random
import time
import urllib.error
import urllib.request
from typing import Any, Optional

RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}
RETRY_LIMIT = 3


class LLMError(RuntimeError):
    """A model call failed. Callers decide whether to retry or give up."""


def _sleep_backoff(attempt: int, retry_after: Optional[str] = None) -> None:
    """Sleep before retry ``attempt`` (0-based). Jitter avoids sync retries."""
    delay = min(8.0, 0.5 * (2 ** attempt))
    if retry_after:
        try:
            delay = min(10.0, max(0.0, float(retry_after)))
        except ValueError:
            pass
    time.sleep(delay * (0.5 + random.random() * 0.5))


def _read_json(response: Any) -> dict[str, Any]:
    try:
        return json.loads(response.read().decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise LLMError(f"backend returned invalid JSON: {exc}") from exc
    except (UnicodeDecodeError, AttributeError) as exc:
        raise LLMError(f"backend returned unreadable data: {exc}") from exc


def _http_detail(exc: urllib.error.HTTPError) -> str:
    try:
        return exc.read().decode("utf-8", "ignore")[:200]
    except Exception:
        return ""


class OllamaClient:
    """Minimal client for ``POST /api/generate``."""

    backend = "ollama"

    def __init__(
        self,
        host: str = "http://127.0.0.1:11434",
        model: str = "qwen2.5-coder:1.5b",
        timeout: int = 300,
        temperature: float = 0.7,
    ) -> None:
        self.host = host.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.temperature = temperature

    def describe(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "model": self.model,
            "endpoint": self.host,
            "temperature": self.temperature,
            "timeout": self.timeout,
        }

    def generate(
        self,
        prompt: str,
        system: Optional[str] = None,
        max_tokens: int = 1200,
        seed: Optional[int] = None,
    ) -> str:
        full_prompt = f"{system}\n\n{prompt}" if system else prompt
        options: dict[str, Any] = {
            "temperature": self.temperature,
            "num_predict": max_tokens,
        }
        if seed is not None:
            options["seed"] = int(seed)
        payload = json.dumps(
            {
                "model": self.model,
                "prompt": full_prompt,
                "stream": False,
                "options": options,
            }
        ).encode("utf-8")

        body: dict[str, Any] = {}
        for attempt in range(RETRY_LIMIT):
            request = urllib.request.Request(
                f"{self.host}/api/generate",
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    body = _read_json(response)
                break
            except urllib.error.HTTPError as exc:
                if exc.code in RETRY_STATUS and attempt < RETRY_LIMIT - 1:
                    _sleep_backoff(attempt, exc.headers.get("Retry-After") if exc.headers else None)
                    continue
                raise LLMError(f"Ollama returned HTTP {exc.code}: {_http_detail(exc)}") from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if attempt < RETRY_LIMIT - 1:
                    _sleep_backoff(attempt)
                    continue
                reason = getattr(exc, "reason", exc)
                raise LLMError(f"cannot reach Ollama at {self.host}: {reason}") from exc

        text = body.get("response")
        if not isinstance(text, str):
            raise LLMError(f"Ollama response has no text field: {sorted(body)[:5]}")
        return text.strip()

    def health(self) -> tuple[bool, str]:
        """Cheap reachability probe used by ``molt doctor``."""
        try:
            with urllib.request.urlopen(f"{self.host}/api/tags", timeout=5) as response:
                names = [
                    item.get("name", "?")
                    for item in _read_json(response).get("models", [])
                ]
        except (urllib.error.URLError, OSError, LLMError) as exc:
            return False, f"unreachable ({exc})"
        if self.model in names:
            return True, f"reachable, model {self.model} loaded"
        if names:
            return True, f"reachable, but {self.model} is not pulled (have: {', '.join(names[:3])})"
        return True, "reachable, no models pulled"


class OpenAICompatClient:
    """Client for any OpenAI-compatible chat completions endpoint.

    The key is held in memory only. It is never logged, never written to disk,
    and never put in a report.
    """

    backend = "openai"

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout: int = 120,
        temperature: float = 0.7,
    ) -> None:
        if not base_url or not base_url.strip():
            raise LLMError("no API base URL: set MOLT_API_BASE")
        self.base_url = base_url.strip().rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.temperature = temperature

    def describe(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "model": self.model,
            "endpoint": self.base_url,
            "temperature": self.temperature,
            "timeout": self.timeout,
        }

    def generate(
        self,
        prompt: str,
        system: Optional[str] = None,
        max_tokens: int = 1200,
        seed: Optional[int] = None,
    ) -> str:
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if seed is not None:
            payload["seed"] = int(seed)

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        body: dict[str, Any] = {}
        for attempt in range(RETRY_LIMIT):
            request = urllib.request.Request(
                f"{self.base_url}/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    body = _read_json(response)
                break
            except urllib.error.HTTPError as exc:
                if exc.code in RETRY_STATUS and attempt < RETRY_LIMIT - 1:
                    _sleep_backoff(attempt, exc.headers.get("Retry-After") if exc.headers else None)
                    continue
                raise LLMError(f"API returned HTTP {exc.code}: {_http_detail(exc)}") from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if attempt < RETRY_LIMIT - 1:
                    _sleep_backoff(attempt)
                    continue
                reason = getattr(exc, "reason", exc)
                raise LLMError(f"API request failed: {reason}") from exc

        return self._text_from(body)

    def _text_from(self, body: dict[str, Any]) -> str:
        choices = body.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMError(f"API response has no choices: {sorted(body)[:5]}")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise LLMError("API response has no message content")
        return content.strip()

    def health(self) -> tuple[bool, str]:
        """Check that the endpoint answers and lists models."""
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        request = urllib.request.Request(f"{self.base_url}/models", headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                body = _read_json(response)
        except urllib.error.HTTPError as exc:
            hint = " (key rejected)" if exc.code in (401, 403) else ""
            return False, f"HTTP {exc.code}{hint}"
        except (urllib.error.URLError, OSError, LLMError) as exc:
            return False, f"unreachable ({exc})"
        names = [item.get("id", "?") for item in body.get("data", []) if isinstance(item, dict)]
        if names:
            return True, f"reachable, {len(names)} models"
        return True, "reachable, no model list"


class DryRunLLM:
    """Deterministic stub backend. Makes no network call.

    It exists so the engine loop, memory and CLI can be exercised without a
    model. Its output is a stub, **not** a real improvement.
    """

    backend = "dry-run"
    model = "dry-run"
    is_dry_run = True

    def __init__(self, replies: Optional[list[str]] = None) -> None:
        self.replies = list(replies or [])
        self.calls = 0

    def describe(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "model": self.model,
            "endpoint": "",
            "temperature": 0.0,
            "timeout": 0,
        }

    def generate(
        self,
        prompt: str,
        system: Optional[str] = None,
        max_tokens: int = 1200,
        seed: Optional[int] = None,
    ) -> str:
        self.calls += 1
        if self.replies:
            return self.replies[(self.calls - 1) % len(self.replies)]
        return (
            "Dry-run attempt {n}.\n"
            "Task text seen by the backend: {task}\n"
            "No model was called."
        ).format(n=self.calls, task=_first_line(prompt))


def build_client(
    backend: str = "ollama",
    *,
    host: str = "http://127.0.0.1:11434",
    model: str = "qwen2.5-coder:1.5b",
    timeout: int = 300,
    api_base: str = "",
    api_key: str = "",
    temperature: float = 0.7,
) -> Any:
    """Pick a backend. ``openai`` means any OpenAI-compatible API."""
    name = (backend or "ollama").strip().lower()
    if name in ("ollama", "local", ""):
        return OllamaClient(
            host=host, model=model, timeout=timeout, temperature=temperature
        )
    if name in ("openai", "openai-compat", "api", "remote"):
        return OpenAICompatClient(
            base_url=api_base,
            model=model,
            api_key=api_key,
            timeout=min(timeout, 120),
            temperature=temperature,
        )
    raise LLMError(f"unknown backend '{backend}' (use 'ollama' or 'openai')")


def _first_line(prompt: str) -> str:
    for line in prompt.splitlines():
        if line.strip():
            return line.strip()[:120]
    return "(empty)"
