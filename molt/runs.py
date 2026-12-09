"""Run manifests and replay.

Every ring records what produced it: backend, model, parameters, seed, the
exact prompt, and hashes of the prompt and the output. A run is one JSON file
under ``.molt/runs/``. ``molt replay`` rebuilds a ring from that file.

The manifest never holds an API key. It holds the endpoint, the model name and
the parameters, which is enough to rebuild the request when the key is in the
environment.
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

DEFAULT_RUNS_DIR = Path(".molt") / "runs"
DEFAULT_MAX_TOKENS = 1200


def sha256_text(text: str) -> str:
    """Stable hash of a prompt or an output."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def new_run_id(now: Optional[datetime] = None) -> str:
    """Timestamp plus random suffix, so two runs in one second differ."""
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{random.randrange(16 ** 6):06x}"


@dataclass
class RingRecord:
    """One ring, with everything needed to replay it."""

    iteration: int
    score: float
    reasoning: str
    seed: int
    is_improvement: bool
    prompt: str
    prompt_sha: str
    output: str
    output_sha: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "iteration": self.iteration,
            "score": round(float(self.score), 4),
            "reasoning": self.reasoning,
            "seed": self.seed,
            "is_improvement": bool(self.is_improvement),
            "prompt": self.prompt,
            "prompt_sha": self.prompt_sha,
            "output": self.output,
            "output_sha": self.output_sha,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RingRecord":
        prompt = str(data.get("prompt", ""))
        output = str(data.get("output", ""))
        return cls(
            iteration=int(data.get("iteration", 0)),
            score=float(data.get("score", 0.0)),
            reasoning=str(data.get("reasoning", "")),
            seed=int(data.get("seed", 0)),
            is_improvement=bool(data.get("is_improvement", False)),
            prompt=prompt,
            prompt_sha=str(data.get("prompt_sha") or sha256_text(prompt)),
            output=output,
            output_sha=str(data.get("output_sha") or sha256_text(output)),
        )


@dataclass
class RunManifest:
    """One engine run: settings, system prompt, and every ring."""

    run_id: str
    task: str
    started: str
    backend: str = ""
    model: str = ""
    judge_model: str = ""
    endpoint: str = ""
    temperature: float = 0.0
    max_tokens: int = DEFAULT_MAX_TOKENS
    timeout: int = 0
    base_seed: int = 0
    persona: str = ""
    system: str = ""
    system_sha: str = ""
    self_judged: bool = False
    allow_self_judge: bool = False
    rings: list[RingRecord] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.system_sha and self.system:
            self.system_sha = sha256_text(self.system)

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "task": self.task,
            "started": self.started,
            "backend": self.backend,
            "model": self.model,
            "judge_model": self.judge_model,
            "endpoint": self.endpoint,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "timeout": self.timeout,
            "base_seed": self.base_seed,
            "persona": self.persona,
            "system": self.system,
            "system_sha": self.system_sha,
            "self_judged": self.self_judged,
            "allow_self_judge": self.allow_self_judge,
            "rings": [ring.as_dict() for ring in self.rings],
            "errors": self.errors,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RunManifest":
        return cls(
            run_id=str(data.get("run_id", "")),
            task=str(data.get("task", "")),
            started=str(data.get("started", "")),
            backend=str(data.get("backend", "")),
            model=str(data.get("model", "")),
            judge_model=str(data.get("judge_model", "")),
            endpoint=str(data.get("endpoint", "")),
            temperature=float(data.get("temperature", 0.0)),
            max_tokens=int(data.get("max_tokens", DEFAULT_MAX_TOKENS)),
            timeout=int(data.get("timeout", 0)),
            base_seed=int(data.get("base_seed", 0)),
            persona=str(data.get("persona", "")),
            system=str(data.get("system", "")),
            system_sha=str(data.get("system_sha", "")),
            self_judged=bool(data.get("self_judged", False)),
            allow_self_judge=bool(data.get("allow_self_judge", False)),
            rings=[
                RingRecord.from_dict(row)
                for row in data.get("rings", [])
                if isinstance(row, dict)
            ],
            errors=[str(error) for error in data.get("errors", [])],
        )

    def ring(self, iteration: int) -> RingRecord:
        for ring in self.rings:
            if ring.iteration == int(iteration):
                return ring
        raise ValueError(f"run {self.run_id} has no ring {iteration}")

    def best_ring(self) -> RingRecord:
        if not self.rings:
            raise ValueError(f"run {self.run_id} has no rings")
        return max(self.rings, key=lambda ring: ring.score)


def write_run(run_dir: Path, manifest: RunManifest) -> Path:
    """Write one manifest, atomically enough for a local tool. Returns the path."""
    directory = Path(run_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{manifest.run_id}.json"
    body = json.dumps(manifest.as_dict(), indent=2, ensure_ascii=False)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(body, encoding="utf-8")
    temp.replace(path)
    return path


def load_run(reference: str | Path, run_dir: Path = DEFAULT_RUNS_DIR) -> RunManifest:
    """Load a run by path, or by id inside ``run_dir``."""
    raw = str(reference)
    candidate = Path(raw)
    if not candidate.exists():
        candidate = Path(run_dir) / (raw if raw.endswith(".json") else f"{raw}.json")
    if not candidate.exists():
        raise FileNotFoundError(f"no run manifest: {reference}")
    data = json.loads(candidate.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"run manifest is not an object: {candidate}")
    return RunManifest.from_dict(data)


def replay_ring(
    manifest: RunManifest,
    iteration: int,
    client: Any,
) -> dict[str, Any]:
    """Re-send one recorded prompt and compare the output hash."""
    ring = manifest.ring(iteration)
    text = client.generate(
        ring.prompt,
        system=manifest.system or None,
        max_tokens=manifest.max_tokens,
        seed=ring.seed,
    )
    actual = sha256_text(str(text))
    return {
        "run_id": manifest.run_id,
        "ring": ring.iteration,
        "model": manifest.model,
        "seed": ring.seed,
        "expected_sha": ring.output_sha,
        "actual_sha": actual,
        "match": actual == ring.output_sha,
        "output": text,
    }
