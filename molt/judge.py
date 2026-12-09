"""Build the judge, separate from the writer when a model is configured.

The engine refuses a judge that is the writer, so every caller that can run a
real backend needs the same rule here. When `judge_model` is empty or equal to
`model`, this returns a judge on the writer and lets the engine raise the guard
error. When it differs, it builds a second client with temperature 0, because
scoring should not roll dice.
"""

from __future__ import annotations

from typing import Any

from .config import Config
from .llm import build_client
from .scoring import LLMJudge


def build_judge(config: Config, writer: Any) -> LLMJudge:
    """Return a judge on a separate model, or on the writer if none is set."""
    model = (config.judge_model or "").strip()
    if not model or model == (config.model or "").strip():
        return LLMJudge(writer)

    client = build_client(
        config.backend,
        host=config.ollama_host,
        model=model,
        timeout=config.timeout,
        api_base=config.api_base,
        api_key=config.api_key,
        temperature=0.0,
    )
    return LLMJudge(client)
