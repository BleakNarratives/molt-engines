"""Runtime configuration.

Every value can be set from the environment, so nothing device-specific is
baked in. The old scripts hardcoded ``/storage/emulated/0/RootBase`` paths,
which made them fail on any other machine.

Environment variables
---------------------
MOLT_BACKEND      ``ollama`` (default) or ``openai`` for any OpenAI-compatible API
MOLT_OLLAMA_HOST  Ollama base URL (default http://127.0.0.1:11434)
MOLT_API_BASE     OpenAI-compatible base URL, e.g. https://api.groq.com/openai/v1
MOLT_API_KEY      API key for that service. Also read from FIREWORKS_API_KEY,
                  GROQ_API_KEY, OPENROUTER_API_KEY, CEREBRAS_API_KEY or
                  TOGETHER_API_KEY when MOLT_API_KEY is empty.
MOLT_MODEL        Model name
MOLT_JUDGE_MODEL  Separate model for scoring. Required for a real backend
                  unless --allow-self-judge is passed.
MOLT_PERSONA      Persona name or path (default none; see molt/personas/)
MOLT_ITERS        Default ring count (default 3)
MOLT_TIMEOUT      Per-request timeout in seconds (default 300)
MOLT_TEMPERATURE  Sampling temperature (default 0.7)
MOLT_SEED         Base seed. Each ring uses seed + ring - 1.
MOLT_LOG_DIR      Directory for memory/log output (default .molt)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_BACKEND = "ollama"
DEFAULT_HOST = "http://127.0.0.1:11434"
DEFAULT_API_BASE = "https://api.fireworks.ai/inference/v1"
DEFAULT_MODEL = "qwen2.5-coder:1.5b"
DEFAULT_ITERS = 3
DEFAULT_TIMEOUT = 300
DEFAULT_TEMPERATURE = 0.7
DEFAULT_LOG_DIR = ".molt"

# Checked in this order when MOLT_API_KEY is empty.
KEY_VARIABLES = (
    "MOLT_API_KEY",
    "FIREWORKS_API_KEY",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    "CEREBRAS_API_KEY",
    "TOGETHER_API_KEY",
)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_optional_int(name: str) -> int | None:
    raw = os.environ.get(name)
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _find_api_key() -> str:
    for name in KEY_VARIABLES:
        value = os.environ.get(name)
        if value:
            return value
    return ""


@dataclass(frozen=True)
class Config:
    """Immutable settings for one engine run."""

    backend: str = DEFAULT_BACKEND
    ollama_host: str = DEFAULT_HOST
    api_base: str = DEFAULT_API_BASE
    api_key: str = field(default="", repr=False)
    model: str = DEFAULT_MODEL
    judge_model: str = ""
    persona: str = ""
    iterations: int = DEFAULT_ITERS
    timeout: int = DEFAULT_TIMEOUT
    temperature: float = DEFAULT_TEMPERATURE
    seed: int | None = None
    log_dir: Path = Path(DEFAULT_LOG_DIR)

    @classmethod
    def from_env(cls, **overrides: object) -> "Config":
        """Read the environment, then apply non-None overrides."""
        values: dict[str, object] = {
            "backend": os.environ.get("MOLT_BACKEND", DEFAULT_BACKEND).strip().lower(),
            "ollama_host": os.environ.get("MOLT_OLLAMA_HOST", DEFAULT_HOST),
            "api_base": os.environ.get("MOLT_API_BASE", DEFAULT_API_BASE),
            "api_key": _find_api_key(),
            "model": os.environ.get("MOLT_MODEL", DEFAULT_MODEL),
            "judge_model": os.environ.get("MOLT_JUDGE_MODEL", ""),
            "persona": os.environ.get("MOLT_PERSONA", ""),
            "iterations": _env_int("MOLT_ITERS", DEFAULT_ITERS),
            "timeout": _env_int("MOLT_TIMEOUT", DEFAULT_TIMEOUT),
            "temperature": _env_float("MOLT_TEMPERATURE", DEFAULT_TEMPERATURE),
            "seed": _env_optional_int("MOLT_SEED"),
            "log_dir": Path(os.environ.get("MOLT_LOG_DIR", DEFAULT_LOG_DIR)),
        }
        values.update({key: value for key, value in overrides.items() if value is not None})
        return cls(**values)  # type: ignore[arg-type]

    @property
    def memory_path(self) -> Path:
        """JSONL file that keeps every accepted improvement."""
        return Path(self.log_dir) / "improvements.jsonl"

    @property
    def runs_dir(self) -> Path:
        """One JSON manifest per engine run."""
        return Path(self.log_dir) / "runs"

    @property
    def uses_api(self) -> bool:
        return self.backend not in ("ollama", "")
