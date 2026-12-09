"""The improvement loop.

One task, N rings. Each ring generates an attempt, scores it, and keeps it if
it beats the best so far.

Behaviour taken from the v4 lineage, plus these fixes:

* A backend failure is retried, then the run stops with a clear error.
  v4 ``continue``-ed on an empty reply, so a dead backend meant N silent
  no-ops and an empty result.
* The first scored attempt is always kept, even at score 0.0. v4 returned an
  empty ``best_output`` when every attempt scored zero.
* The judge never raises. If the model's score cannot be parsed, a
  deterministic heuristic scores the attempt instead.
* A judge that is the same model as the writer is refused, unless the caller
  says so on the record. A model that grades its own work inflates every score.
* Every ring is recorded with its seed, prompt hash and settings, so the run
  can be replayed. See :mod:`molt.runs`.
"""

from __future__ import annotations

import inspect
import random
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from .llm import LLMError
from .memory import ImprovementMemory
from .persona import compose_system
from .runs import (
    DEFAULT_MAX_TOKENS,
    RingRecord,
    RunManifest,
    new_run_id,
    sha256_text,
    write_run,
)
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
    run_id: str = ""
    run_path: str = ""
    judge_model: str = ""
    self_judged: bool = False
    manifest: Optional[RunManifest] = None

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
            "run_id": self.run_id,
            "run_path": self.run_path,
            "judge_model": self.judge_model,
            "self_judged": self.self_judged,
            "attempts": [attempt.as_dict() for attempt in self.attempts],
        }


def _model_name(client: Any) -> str:
    return str(getattr(client, "model", "") or "").strip()


def _is_dry(client: Any) -> bool:
    return bool(getattr(client, "is_dry_run", False)) or _model_name(client) == "dry-run"


def _backend_info(client: Any) -> dict[str, Any]:
    describe = getattr(client, "describe", None)
    if callable(describe):
        try:
            info = dict(describe())
            if info:
                return info
        except Exception:
            pass
    return {
        "backend": type(client).__name__,
        "model": _model_name(client),
        "endpoint": "",
        "temperature": 0.0,
        "timeout": 0,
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
        run_dir: Optional[Path] = None,
        allow_self_judge: bool = False,
        seed: Optional[int] = None,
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
        self.run_dir = Path(run_dir) if run_dir is not None else None
        self.allow_self_judge = bool(allow_self_judge)
        self.base_seed = (
            int(seed) if seed is not None else random.SystemRandom().randrange(1, 2**31 - 1)
        )
        self.self_judged = False
        self._check_judge_separation()

    def _check_judge_separation(self) -> None:
        """Refuse a judge that is the writer, unless the risk is accepted."""
        writer = _model_name(self.llm)
        judge_llm = getattr(self.judge, "llm", None)
        judge_model = _model_name(judge_llm)
        self.judge_model = judge_model

        if not writer or not judge_model:
            return
        if _is_dry(self.llm) or _is_dry(judge_llm):
            return
        if writer != judge_model:
            return

        self.self_judged = True
        if self.allow_self_judge:
            return
        raise ValueError(
            f"judge model '{judge_model}' equals the writer model, so the scores "
            "would be self-judged. Set MOLT_JUDGE_MODEL or --judge-model to a "
            "different model, or pass --allow-self-judge to record the run as "
            "self-judged."
        )

    def run(self, task: str, iterations: Optional[int] = None) -> RunReport:
        """Run the loop. Never raises for a backend or judge failure."""
        task = (task or "").strip()
        if not task:
            raise ValueError("task must not be empty")

        rings = self.iterations if iterations is None else max(1, int(iterations))
        report = RunReport(task=task)
        info = _backend_info(self.llm)
        manifest = RunManifest(
            run_id=new_run_id(),
            task=task,
            started=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            backend=str(info.get("backend", "")),
            model=str(info.get("model", "")),
            judge_model=self.judge_model,
            endpoint=str(info.get("endpoint", "")),
            temperature=float(info.get("temperature", 0.0) or 0.0),
            max_tokens=DEFAULT_MAX_TOKENS,
            timeout=int(info.get("timeout", 0) or 0),
            base_seed=self.base_seed,
            persona=self._persona_label(),
            system=self.system_prompt,
            system_sha=sha256_text(self.system_prompt),
            self_judged=self.self_judged,
            allow_self_judge=self.allow_self_judge,
        )

        failures = 0
        best_kept = False

        for index in range(1, rings + 1):
            prompt = build_improve_prompt(task, report.attempts)
            seed = self.base_seed + index - 1
            try:
                output = (self._generate(prompt, seed) or "").strip()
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

            manifest.rings.append(
                RingRecord(
                    iteration=index,
                    score=float(score),
                    reasoning=str(reasoning),
                    seed=seed,
                    is_improvement=is_improvement,
                    prompt=prompt,
                    prompt_sha=sha256_text(prompt),
                    output=output,
                    output_sha=sha256_text(output),
                )
            )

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

        report.run_id = manifest.run_id
        report.judge_model = self.judge_model
        report.self_judged = self.self_judged
        report.manifest = manifest
        manifest.errors = list(report.errors)

        if self.run_dir is not None:
            try:
                report.run_path = str(write_run(self.run_dir, manifest))
            except OSError as exc:
                report.errors.append(f"could not write run manifest: {exc}")
                manifest.errors = list(report.errors)

        return report

    def _persona_label(self) -> str:
        """A short name for the manifest. The full text is already in `system`."""
        text = self.system_prompt
        if "Mike's Esoteric Helper" in text:
            return "esoteric_helper"
        return ""

    def _generate(self, prompt: str, seed: int) -> str:
        """Call the backend with a seed, if it accepts one."""
        method = self.llm.generate
        try:
            params = inspect.signature(method).parameters
        except (TypeError, ValueError):
            params = {}
        if "seed" in params:
            return method(prompt, system=self.system_prompt, seed=seed)
        return method(prompt, system=self.system_prompt)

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
