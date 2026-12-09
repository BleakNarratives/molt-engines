"""HTTP bridge to Ollama, plus a stub backend for dry runs.

Uses ``urllib`` only. The v4 scripts imported ``requests`` at module level,
so they crashed on a fresh Termux install before printing anything.

Every backend implements::

    generate(prompt: str, system: str | None = None, max_tokens: int = 1200) -> str

and raises :class:`LLMError` when the call fails.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Optional


class LLMError(RuntimeError):
    """A model call failed. Callers decide whether to retry or give up."""


class OllamaClient:
    """Minimal client for ``POST /api/generate``."""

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

    def generate(
        self,
        prompt: str,
        system: Optional[str] = None,
        max_tokens: int = 1200,
    ) -> str:
        full_prompt = f"{system}\n\n{prompt}" if system else prompt
        payload = json.dumps(
            {
                "model": self.model,
                "prompt": full_prompt,
                "stream": False,
                "options": {
                    "temperature": self.temperature,
                    "num_predict": max_tokens,
                },
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.host}/api/generate",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise LLMError(f"cannot reach Ollama at {self.host}: {exc.reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise LLMError(f"Ollama request failed: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise LLMError(f"Ollama returned invalid JSON: {exc}") from exc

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
                    for item in json.loads(response.read().decode("utf-8")).get(
                        "models", []
                    )
                ]
        except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
            return False, f"unreachable ({exc})"
        if self.model in names:
            return True, f"reachable, model {self.model} loaded"
        if names:
            return True, f"reachable, but {self.model} is not pulled (have: {', '.join(names[:3])})"
        return True, "reachable, no models pulled"


class DryRunLLM:
    """Deterministic stub backend. Makes no network call.

    It exists so the engine loop, memory and CLI can be exercised without
    Ollama. Its output is a stub, **not** a real improvement.
    """

    def __init__(self, replies: Optional[list[str]] = None) -> None:
        self.replies = list(replies or [])
        self.calls = 0

    def generate(
        self,
        prompt: str,
        system: Optional[str] = None,
        max_tokens: int = 1200,
    ) -> str:
        self.calls += 1
        if self.replies:
            return self.replies[(self.calls - 1) % len(self.replies)]
        return (
            "Dry-run attempt {n}.\n"
            "Task text seen by the backend: {task}\n"
            "No model was called."
        ).format(n=self.calls, task=_first_line(prompt))


def _first_line(prompt: str) -> str:
    for line in prompt.splitlines():
        if line.strip():
            return line.strip()[:120]
    return "(empty)"
