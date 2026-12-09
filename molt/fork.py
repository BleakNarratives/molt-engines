"""Prompt forking engine.

Takes one baseline prompt (the parent) and asks the model for N distinct
forks. The instructions live in ``molt/prompts/prompt_forker.md`` so they can
be edited without touching Python.

The parent prompt normally comes from the improvement log: ``molt fork
--from-log`` picks the highest-scoring task that :class:`ImprovementMemory`
has recorded. That keeps the forker inside the loop the engine already runs.

The model is asked for one JSON object (see the output contract at the end of
the prompt file). :func:`parse_fork_report` reads it tolerantly: fenced JSON
and JSON wrapped in prose both work.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .memory import ImprovementMemory

PROMPT_PATH = Path(__file__).with_name("prompts") / "prompt_forker.md"

BASELINE_TOKEN = "[[BASELINE PROMPT]]"
COUNT_TOKEN = "[[NUMBER OF FORKS]]"
TOPIC_TOKEN = "[[TOPIC OR DOMAIN]]"
AUDIENCE_TOKEN = "[[AUDIENCE]]"
DEFAULT_TOPIC = "(not specified — choose the domains that fit the baseline)"
DEFAULT_AUDIENCE = "(not specified — vary the audience across forks)"


class ForkError(RuntimeError):
    """The forking step could not produce usable forks."""


@dataclass
class Fork:
    """One child prompt."""

    name: str
    prompt: str
    type: str = ""
    concept: str = ""
    difference: str = ""
    best_for: str = ""
    framework: str = ""
    audience: str = ""
    output_format: str = ""
    score: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": self.type,
            "concept": self.concept,
            "difference": self.difference,
            "best_for": self.best_for,
            "framework": self.framework,
            "audience": self.audience,
            "output_format": self.output_format,
            "score": self.score,
            "prompt": self.prompt,
        }


@dataclass
class ForkReport:
    """Parent analysis plus the forks that came back."""

    baseline: str
    forks: list[Fork] = field(default_factory=list)
    core_capability: str = ""
    primary_intent: str = ""
    main_mechanism: str = ""
    expansion_opportunities: list[str] = field(default_factory=list)
    top_five: list[str] = field(default_factory=list)
    most_unexpected: str = ""
    evolution_path: list[str] = field(default_factory=list)
    model: str = ""
    generated_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )

    @property
    def ok(self) -> bool:
        return bool(self.forks)

    def as_dict(self) -> dict[str, Any]:
        return {
            "baseline": self.baseline,
            "core_capability": self.core_capability,
            "primary_intent": self.primary_intent,
            "main_mechanism": self.main_mechanism,
            "expansion_opportunities": self.expansion_opportunities,
            "forks": [fork.as_dict() for fork in self.forks],
            "top_five": self.top_five,
            "most_unexpected": self.most_unexpected,
            "evolution_path": self.evolution_path,
            "model": self.model,
            "generated_at": self.generated_at,
        }

    def markdown(self) -> str:
        lines = [
            "# Prompt forks",
            "",
            f"Generated: {self.generated_at}",
            f"Model: {self.model or 'unknown'}",
            "",
            "## Parent prompt",
            "",
            _block(self.baseline),
            "",
            "## Analysis",
            "",
            f"- Core capability: {self.core_capability or '(not given)'}",
            f"- Primary intent: {self.primary_intent or '(not given)'}",
            f"- Main mechanism: {self.main_mechanism or '(not given)'}",
        ]
        if self.expansion_opportunities:
            lines.append("- Expansion opportunities:")
            lines.extend(f"  - {item}" for item in self.expansion_opportunities)
        lines.append("")

        lines.extend(["## Forks", ""])
        for fork in self.forks:
            lines.extend(
                [
                    f"### {fork.name}",
                    "",
                    f"- Type: {fork.type or '(not given)'}",
                    f"- Audience: {fork.audience or '(not given)'}",
                    f"- Output: {fork.output_format or '(not given)'}",
                    f"- Framework: {fork.framework or '(not given)'}",
                    f"- Score: {fork.score:g}/10",
                    f"- Concept: {fork.concept or '(not given)'}",
                    f"- Difference: {fork.difference or '(not given)'}",
                    f"- Best for: {fork.best_for or '(not given)'}",
                    "",
                    "Full prompt:",
                    "",
                    _block(fork.prompt),
                    "",
                ]
            )

        if self.top_five:
            lines.extend(["## Top five", ""])
            lines.extend(f"{index}. {name}" for index, name in enumerate(self.top_five, 1))
            lines.append("")

        if self.most_unexpected:
            lines.extend(["## Most unexpected", "", self.most_unexpected, ""])

        if self.evolution_path:
            lines.extend(["## Evolution path", "", " -> ".join(self.evolution_path), ""])

        return "\n".join(lines)


class PromptForker:
    """Build the forking prompt, call the model, parse the reply."""

    def __init__(
        self,
        llm: Any,
        prompt_path: Optional[Path] = None,
        persona: str = "",
    ) -> None:
        self.llm = llm
        self.prompt_path = Path(prompt_path) if prompt_path else PROMPT_PATH
        self.persona = (persona or "").strip()

    def load_template(self) -> str:
        try:
            return self.prompt_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ForkError(f"cannot read fork prompt at {self.prompt_path}: {exc}") from exc

    def build(
        self,
        baseline: str,
        n: int = 5,
        topic: str = "",
        audience: str = "",
    ) -> str:
        """Fill the prompt file with the baseline and the run settings."""
        baseline = (baseline or "").strip()
        if not baseline:
            raise ForkError("baseline prompt must not be empty")

        text = self.load_template()
        missing = [
            token
            for token in (BASELINE_TOKEN, COUNT_TOKEN, TOPIC_TOKEN, AUDIENCE_TOKEN)
            if token not in text
        ]
        if missing:
            raise ForkError(f"fork prompt is missing placeholders: {', '.join(missing)}")

        return (
            text.replace(BASELINE_TOKEN, baseline)
            .replace(COUNT_TOKEN, str(max(1, int(n))))
            .replace(TOPIC_TOKEN, topic.strip() or DEFAULT_TOPIC)
            .replace(AUDIENCE_TOKEN, audience.strip() or DEFAULT_AUDIENCE)
        )

    def generate(
        self,
        baseline: str,
        n: int = 5,
        topic: str = "",
        audience: str = "",
    ) -> ForkReport:
        """Run one forking pass. Raises :class:`ForkError` on any failure."""
        prompt = self.build(baseline, n=n, topic=topic, audience=audience)
        max_tokens = 1500 + 400 * max(1, int(n))
        try:
            reply = self.llm.generate(
                prompt,
                system=self.persona or None,
                max_tokens=max_tokens,
            )
        except Exception as exc:
            raise ForkError(f"model call failed: {exc}") from exc

        data = parse_fork_data(reply)
        report = report_from_data(data, baseline=baseline)
        report.model = str(getattr(self.llm, "model", "") or "")
        return report


def parse_fork_data(text: str) -> dict[str, Any]:
    """Read the model's JSON object, inside fences or prose if needed."""
    if not text or not text.strip():
        raise ForkError("model returned nothing")

    clean = re.sub(r"```(?:json)?|```", "", text).strip()
    for candidate in (clean, _brace_slice(clean)):
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(data, dict):
            return data

    raise ForkError("model reply is not a JSON object")


def report_from_data(data: dict[str, Any], baseline: str = "") -> ForkReport:
    """Turn the parsed object into a report. Drops forks without a prompt."""
    forks: list[Fork] = []
    for item in data.get("forks") or []:
        if not isinstance(item, dict):
            continue
        fork = _fork_from(item)
        if fork is not None:
            forks.append(fork)

    if not forks:
        raise ForkError("model returned no usable forks (each fork needs a name and a prompt)")

    report = ForkReport(
        baseline=baseline.strip(),
        forks=forks,
        core_capability=_text(data.get("core_capability")),
        primary_intent=_text(data.get("primary_intent")),
        main_mechanism=_text(data.get("main_mechanism")),
        expansion_opportunities=_text_list(data.get("expansion_opportunities")),
        most_unexpected=_unexpected(data.get("most_unexpected")),
        evolution_path=_text_list(data.get("evolution_path")),
    )

    names = {fork.name for fork in forks}
    top = [
        name
        for name in _text_list(data.get("top_five"))
        if name in names
    ]
    if not top:
        ranked = sorted(forks, key=lambda fork: fork.score, reverse=True)
        top = [fork.name for fork in ranked[:5]]
    report.top_five = top
    return report


def _fork_from(item: dict[str, Any]) -> Optional[Fork]:
    name = _text(_pick(item, "name", "fork_name", "title"))
    prompt = _text(_pick(item, "prompt", "full_prompt", "standalone_prompt"))
    if not name or not prompt:
        return None
    return Fork(
        name=name,
        prompt=prompt,
        type=_text(_pick(item, "type", "fork_type")),
        concept=_text(_pick(item, "concept", "direction", "idea")),
        difference=_text(_pick(item, "difference", "primary_difference", "why_different")),
        best_for=_text(_pick(item, "best_for", "use_when")),
        framework=_text(_pick(item, "framework", "reasoning", "reasoning_framework")),
        audience=_text(_pick(item, "audience", "target_audience")),
        output_format=_text(_pick(item, "output_format", "output")),
        score=_score(_pick(item, "score", "quality_score")),
    )


def baseline_from_log(
    memory: ImprovementMemory,
    selector: str = "",
) -> tuple[str, dict[str, Any]]:
    """Pick a baseline prompt from the improvement log.

    Without a selector, the highest-scoring entry wins. A selector matches a
    ``task_key`` exactly, or appears in the stored task text.
    """
    entries = [row for row in memory.entries() if str(row.get("task", "")).strip()]
    if selector:
        needle = selector.strip().lower()
        entries = [
            row
            for row in entries
            if row.get("task_key") == selector.strip()
            or needle in str(row.get("task", "")).lower()
        ]
    if not entries:
        where = f" matching '{selector}'" if selector else ""
        raise ForkError(f"no logged task{where} in {memory.path}")

    best = max(entries, key=lambda row: float(row.get("score", 0.0)))
    return str(best.get("task", "")).strip(), best


def _pick(item: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in item and item[name] not in (None, ""):
            return item[name]
    return ""


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        return _text(_pick(value, "name", "description", "text"))
    return ""


def _text_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, list):
        items = [_text(item) for item in value]
        return [item for item in items if item]
    return []


def _unexpected(value: Any) -> str:
    if isinstance(value, dict):
        name = _text(_pick(value, "name", "fork"))
        why = _text(_pick(value, "why", "reason", "explanation"))
        if name and why:
            return f"{name} — {why}"
        return name or why
    return _text(value)


def _score(value: Any) -> float:
    try:
        score = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(1.0, min(10.0, score)) if score else 0.0


def _brace_slice(text: str) -> str:
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return ""
    return text[start : end + 1]


def _block(text: str) -> str:
    """Fence a block so a prompt containing backticks cannot break the file."""
    return "````\n" + text.strip() + "\n````"
