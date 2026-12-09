"""Score parsing and a fallback judge.

The v3 engine scored output with ``0.90 if "def " in output else 0.50``.
v4 asked the model instead, which is right, but its parser gave up whenever
the reply was not bare JSON. This module keeps the v4 idea and makes the
parsing tolerant.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional, Tuple

PARSE_FAILED_SCORE = 0.5

_FENCE = re.compile(r"```(?:json)?|```", re.IGNORECASE)
_SCORE_KEY = re.compile(r'"?score"?\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)', re.IGNORECASE)
_PERCENT = re.compile(r"\b([0-9]{1,3})\s*%")
_BARE_NUMBER = re.compile(r"(?<![\w.])(0?\.\d+|1\.0+|0|1)(?![\w.])")
_CODE_HINT = re.compile(r"\b(def|class|import|return|function|const|let|SELECT|CREATE)\b")

EVALUATE_SYSTEM = """You are a strict technical evaluator for a code improvement engine.
Score the output on a scale from 0.0 to 1.0.

Scoring guide:
  0.9-1.0  Excellent. Specific, correct, clearly better than the baseline.
  0.7-0.8  Good. Mostly correct with minor gaps.
  0.5-0.6  Mediocre. Generic, vague or partly correct.
  0.3-0.4  Poor. Off-topic or unhelpful.
  0.0-0.2  Useless. Empty, broken or harmful.

Return ONLY a JSON object like this and nothing else:
{"score": 0.75, "reasoning": "one sentence explanation"}"""


def clamp(value: float) -> float:
    """Force a score into [0.0, 1.0]."""
    return max(0.0, min(1.0, float(value)))


def _coerce(raw: Any) -> Optional[float]:
    """Turn a model-supplied value into a 0..1 score, or None.

    Models sometimes answer ``85`` or ``"0.85"`` instead of ``0.85``.
    """
    if isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    # 85 -> 0.85 (percent form). 1.7 just clamps to 1.0; it is not a percent.
    if 2.0 <= value <= 100.0:
        value = value / 100.0
    return clamp(value)


def parse_score(text: str) -> Tuple[Optional[float], str]:
    """Parse a model reply into ``(score, reasoning)``.

    Handles fenced JSON, JSON with leading prose, ``score: 0.8``, ``80%``
    and a bare float. Returns ``(None, "")`` when no number is found.
    """
    if not text or not text.strip():
        return None, ""

    clean = _FENCE.sub("", text).strip()

    # 1. Strict JSON, with or without surrounding prose.
    for candidate in (clean, _json_slice(clean)):
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(data, dict) and "score" in data:
            score = _coerce(data.get("score"))
            if score is not None:
                return score, str(data.get("reasoning", ""))[:300].strip()
        if isinstance(data, (int, float)):
            score = _coerce(data)
            if score is not None:
                return score, "bare number"

    # 2. Key/value, then percent, then a bare number in range.
    match = _SCORE_KEY.search(clean)
    if match:
        score = _coerce(match.group(1))
        if score is not None:
            return score, _reasoning_hint(clean)

    match = _PERCENT.search(clean)
    if match:
        percent = float(match.group(1))
        if 0.0 <= percent <= 100.0:
            return clamp(percent / 100.0), _reasoning_hint(clean)

    match = _BARE_NUMBER.search(clean)
    if match:
        score = _coerce(match.group(1))
        if score is not None:
            return score, _reasoning_hint(clean)

    return None, ""


def _json_slice(text: str) -> str:
    """Return the first ``{...}`` block, if it looks complete."""
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return ""
    return text[start : end + 1]


def _reasoning_hint(text: str) -> str:
    line = text.strip().replace("\n", " ")
    return line[:200]


def heuristic_score(
    task: str,
    output: str,
    previous_best: Optional[str] = None,
) -> Tuple[float, str]:
    """Deterministic score used when the model's judgement is unusable.

    It is coarse on purpose. It exists so a broken evaluator degrades the
    result instead of crashing the run.
    """
    if not output or not output.strip():
        return 0.0, "heuristic: empty output"

    text = output.strip()
    score = 0.35
    reasons = ["non-empty"]
    if len(text) >= 120:
        score += 0.10
        reasons.append("substantial length")
    if text.count("\n") >= 3:
        score += 0.05
        reasons.append("structured")
    if _CODE_HINT.search(text):
        score += 0.10
        reasons.append("code-like")
    overlap = _keyword_overlap(task, text)
    if overlap >= 2:
        score += 0.10
        reasons.append(f"{overlap} task terms covered")
    if previous_best and text == previous_best.strip():
        score -= 0.20
        reasons.append("identical to previous best")

    return clamp(score), "heuristic: " + ", ".join(reasons)


def _keyword_overlap(task: str, text: str) -> int:
    words = {word for word in re.findall(r"[a-z]{4,}", task.lower())}
    lowered = text.lower()
    return sum(1 for word in words if word in lowered)


class LLMJudge:
    """Callable judge: ask the model, fall back to heuristics."""

    def __init__(self, llm: Any, max_tokens: int = 120) -> None:
        self.llm = llm
        self.max_tokens = max_tokens

    def __call__(
        self,
        task: str,
        output: str,
        previous_best: Optional[str] = None,
    ) -> Tuple[float, str]:
        comparison = ""
        if previous_best:
            comparison = f"\n\nPrevious best for comparison:\n{previous_best[:400]}"
        prompt = (
            f"Task: {task}\n\n"
            f"Output to evaluate:\n{output[:1200]}"
            f"{comparison}\n\n"
            "Score this output. Return only JSON."
        )
        try:
            raw = self.llm.generate(
                prompt,
                system=EVALUATE_SYSTEM,
                max_tokens=self.max_tokens,
            )
        except Exception as exc:  # backend failure must not kill the run
            score, reasoning = heuristic_score(task, output, previous_best)
            return score, f"{reasoning} (judge call failed: {exc})"

        score, reasoning = parse_score(raw)
        if score is None:
            fallback, why = heuristic_score(task, output, previous_best)
            return fallback, f"{why} (unparseable judge reply)"
        return score, reasoning
