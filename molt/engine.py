"""The improvement loop.

One task, N rings. Each ring generates an attempt, scores it, and keeps it if
it beats the best so far.

Behaviour taken from the v4 lineage, plus three fixes:

* A backend failure is retried, then the run stops with a clear error.
  v4 ``continue``-ed on an empty reply, so a dead backend meant N silent
  no-ops and an empty result.
* The first scored attempt is always kept, even at score 0.0. v4 returned an
  empty ``best_output`` when every attempt scored zero.
* The judge never raises. If the model's score cannot be parsed, a
  deterministic heuristic scores the attempt instead.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .llm import LLMError
from .memory import ImprovementMemory
from .persona import compose_system
from .scoring import LLMJudge, heuristic_score

IMPROVE_SYSTEM = """You are MoLT, a recursive improvement engine.
Take the task and the previous attempts, and produce a meaningfully better version.

Rules:
- Improve on what came before. Do not repeat the same output.
- Be specific and practical. No filler.
- If the task involves code, return working code.
- If it involves analysis, return structured, actionable text.
- Be concise. Quality over length."""

Judge = Callable[[str, str, Optional[str]], "tuple[float, str]"]


@dataclass
class Attempt:
    """One scored ring."""

    iteration: int
    output: str
    score: float
    reasoning: str
    is_improvement: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "iteration": self.iteration,
            "score": round(self.score, 4),
            "reasoning": self.reasoning,
            "is_improvement": self.is_improvement,
            "output": self.output,
        }


@dataclass
class RunReport:
    """Result of one engine run."""

    task: str
    attempts: list[Attempt] = field(default_factory=list)
    best_output: str = ""
    best_score: float = 0.0
    errors: list[str] = field(default_factory=list)

    @property
    def improvements(self) -> int:
        return sum(1 for attempt in self.attempts if attempt.is_improvement)

    @property
    def ok(self) -> bool:
        return bool(self.attempts) and not self.errors

    def as_dict(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "best_output": self.best_output,
            "best_score": round(self.best_score, 4),
            "ok": self.ok,
            "improvements": self.improvements,
            "iterations": len(self.attempts),
            "errors": self.errors,
            "attempts": [attempt.as_dict() for attempt in self.attempts],
        }


class MoltEngine:
    """Generate, judge, keep the best."""

    def __init__(
        self,
        llm: Any,
        *,
        judge: Optional[Judge] = None,
        memory: Optional[ImprovementMemory] = None,
        iterations: int = 3,
        min_delta: float = 0.0,
        max_failures: int = 2,
        persona: str = "",
        on_attempt: Optional[Callable[[Attempt], None]] = None,
    ) -> None:
        self.llm = llm
        # The persona rides on the generation pass. The judge stays neutral on
        # purpose: a persona that praises its own work would inflate scores.
        self.system_prompt = compose_system(persona, IMPROVE_SYSTEM)
        self.judge: Judge = judge or LLMJudge(llm)
        self.memory = memory
        self.iterations = max(1, int(iterations))
        self.min_delta = max(0.0, float(min_delta))
        self.max_failures = max(1, int(max_failures))
        self.on_attempt = on_attempt

    def run(self, task: str, iterations: Optional[int] = None) -> RunReport:
        """Run the loop. Never raises for a backend or judge failure."""
        task = (task or "").strip()
        if not task:
            raise ValueError("task must not be empty")

        rings = self.iterations if iterations is None else max(1, int(iterations))
        report = RunReport(task=task)
        failures = 0
        best_kept = False

        for index in range(1, rings + 1):
            prompt = build_improve_prompt(task, report.attempts)
            try:
                output = (self.llm.generate(prompt, system=self.system_prompt) or "").strip()
            except LLMError as exc:
                failures += 1
                report.errors.append(f"ring {index}: {exc}")
                if failures >= self.max_failures:
                    report.errors.append(
                        f"stopped after {failures} consecutive backend failures"
                    )
                    break
                continue

            if not output:
                failures += 1
                report.errors.append(f"ring {index}: backend returned an empty response")
                if failures >= self.max_failures:
                    report.errors.append(
                        f"stopped after {failures} consecutive empty responses"
                    )
                    break
                continue

            failures = 0
            score, reasoning = self._score(task, output, report.best_output)
            is_improvement = (not best_kept) or score > report.best_score + self.min_delta
            if is_improvement:
                report.best_score = score
                report.best_output = output
                best_kept = True
                if self.memory is not None:
                    stored = self.memory.store(
                        task,
                        {"score": score, "reasoning": reasoning, "output": output},
                    )
                    if not stored:
                        report.errors.append(f"ring {index}: could not write memory")

            attempt = Attempt(
                iteration=index,
                output=output,
                score=score,
                reasoning=reasoning,
                is_improvement=is_improvement,
            )
            report.attempts.append(attempt)
            if self.on_attempt is not None:
                self.on_attempt(attempt)

        return report

    def _score(
        self,
        task: str,
        output: str,
        previous_best: str,
    ) -> tuple[float, str]:
        """Judge one attempt; a broken judge falls back to heuristics."""
        try:
            score, reasoning = self.judge(task, output, previous_best or None)
        except Exception as exc:  # defensive: no judge crash may end the run
            score, reasoning = heuristic_score(task, output, previous_best or None)
            reasoning = f"{reasoning} (judge raised: {exc})"
        return float(score), str(reasoning)


def build_improve_prompt(task: str, attempts: list[Attempt], limit: int = 2) -> str:
    """Task plus the last ``limit`` attempts, trimmed to keep the prompt small."""
    if not attempts:
        return f"Task: {task}\n\nThis is the first attempt. Do your best."

    lines = [f"Task: {task}", "", f"Previous attempts (total {len(attempts)}):"]
    for attempt in attempts[-limit:]:
        lines.append(
            f"\nAttempt {attempt.iteration} (score {attempt.score:.2f}):\n"
            f"{attempt.output[:600]}"
        )
    lines.append("\nNow generate a meaningfully better version.")
    return "\n".join(lines)
