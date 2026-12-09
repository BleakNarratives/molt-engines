"""Runtime configuration.

Every value can be set from the environment, so nothing device-specific is
baked in. The old scripts hardcoded ``/storage/emulated/0/RootBase`` paths,
which made them fail on any other machine.

Environment variables
---------------------
MOLT_OLLAMA_HOST  Ollama base URL (default http://127.0.0.1:11434)
MOLT_MODEL        Model name (default qwen2.5-coder:1.5b)
MOLT_ITERS        Default ring count (default 3)
MOLT_TIMEOUT      Per-request timeout in seconds (default 300)
MOLT_LOG_DIR      Directory for memory/log output (default .molt)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_HOST = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen2.5-coder:1.5b"
DEFAULT_ITERS = 3
DEFAULT_TIMEOUT = 300
DEFAULT_LOG_DIR = ".molt"


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Config:
    """Immutable settings for one engine run."""

    ollama_host: str = DEFAULT_HOST
    model: str = DEFAULT_MODEL
    iterations: int = DEFAULT_ITERS
    timeout: int = DEFAULT_TIMEOUT
    log_dir: Path = Path(DEFAULT_LOG_DIR)

    @classmethod
    def from_env(cls, **overrides: object) -> "Config":
        """Read the environment, then apply non-None overrides."""
        values: dict[str, object] = {
            "ollama_host": os.environ.get("MOLT_OLLAMA_HOST", DEFAULT_HOST),
            "model": os.environ.get("MOLT_MODEL", DEFAULT_MODEL),
            "iterations": _env_int("MOLT_ITERS", DEFAULT_ITERS),
            "timeout": _env_int("MOLT_TIMEOUT", DEFAULT_TIMEOUT),
            "log_dir": Path(os.environ.get("MOLT_LOG_DIR", DEFAULT_LOG_DIR)),
        }
        values.update({key: value for key, value in overrides.items() if value is not None})
        return cls(**values)  # type: ignore[arg-type]

    @property
    def memory_path(self) -> Path:
        """JSONL file that keeps every accepted improvement."""
        return Path(self.log_dir) / "improvements.jsonl"
