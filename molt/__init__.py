"""MoLT — recursive improvement engine (consolidated).

This package replaces the scattered molt*.py variants in ``molt_staging/``
with one small, testable core.

Public surface::

    from molt import MoltEngine, OllamaClient, Config
"""

from .config import Config
from .engine import Attempt, MoltEngine, RunReport
from .fork import Fork, ForkError, ForkReport, PromptForker
from .llm import DryRunLLM, LLMError, OllamaClient
from .memory import ImprovementMemory

__version__ = "5.0.0"

__all__ = [
    "Attempt",
    "Config",
    "DryRunLLM",
    "Fork",
    "ForkError",
    "ForkReport",
    "ImprovementMemory",
    "LLMError",
    "MoltEngine",
    "OllamaClient",
    "PromptForker",
    "RunReport",
    "__version__",
]
