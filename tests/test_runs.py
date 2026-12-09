"""Run manifests, the judge guard, and replay."""

import json
from pathlib import Path

import pytest

from molt.engine import MoltEngine
from molt.llm import DryRunLLM
from molt.runs import (
    RingRecord,
    RunManifest,
    load_run,
    new_run_id,
    replay_ring,
    sha256_text,
    write_run,
)
from molt.scoring import LLMJudge


class NamedLLM:
    """A stub with a model name, a seed-aware generate, and no network."""

    def __init__(self, model="writer-1", reply="output"):
        self.model = model
        self.reply = reply
        self.calls = []

    def generate(self, prompt, system=None, max_tokens=1200, seed=None):
        self.calls.append({"prompt": prompt, "system": system, "seed": seed})
        return self.reply

    def describe(self):
        return {
            "backend": "test",
            "model": self.model,
            "endpoint": "memory://test",
            "temperature": 0.0,
            "timeout": 1,
        }


def fixed_judge(score=0.5):
    return lambda task, output, previous=None: (score, "fixed")


def test_prompt_hash_is_stable_and_sensitive():
    assert sha256_text("abc") == sha256_text("abc")
    assert sha256_text("abc") != sha256_text("abd")
    assert sha256_text("") == sha256_text("")


def test_run_id_is_unique():
    assert new_run_id() != new_run_id()


def test_manifest_round_trip(tmp_path):
    manifest = RunManifest(
        run_id="r1",
        task="task",
        started="2026-12-09T00:00:00+00:00",
        system="system text",
        rings=[
            RingRecord(
                iteration=1,
                score=0.5,
                reasoning="why",
                seed=7,
                is_improvement=True,
                prompt="p",
                prompt_sha=sha256_text("p"),
                output="o",
                output_sha=sha256_text("o"),
            )
        ],
    )
    path = write_run(tmp_path, manifest)
    loaded = load_run("r1", tmp_path)

    assert loaded.task == "task"
    assert loaded.rings[0].seed == 7
    assert loaded.system_sha == sha256_text("system text")
    assert json.loads(path.read_text(encoding="utf-8"))["run_id"] == "r1"
    assert not path.with_suffix(".json.tmp").exists()


def test_load_run_rejects_unknown_id(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_run("nope", tmp_path)


def test_engine_records_every_ring(tmp_path):
    engine = MoltEngine(
        NamedLLM(),
        judge=fixed_judge(),
        iterations=2,
        run_dir=tmp_path,
        seed=100,
    )
    report = engine.run("task")

    assert report.run_id
    assert Path(report.run_path).exists()
    loaded = load_run(report.run_id, tmp_path)
    assert loaded.model == "writer-1"
    assert [ring.seed for ring in loaded.rings] == [100, 101]
    assert loaded.rings[0].prompt_sha == sha256_text(loaded.rings[0].prompt)
    assert loaded.rings[1].prompt != loaded.rings[0].prompt
    assert loaded.base_seed == 100


def test_manifest_has_no_api_key(tmp_path):
    engine = MoltEngine(NamedLLM(), judge=fixed_judge(), iterations=1, run_dir=tmp_path)
    report = engine.run("task")
    body = Path(report.run_path).read_text(encoding="utf-8")
    assert "Authorization" not in body
    assert "api_key" not in body


def test_replay_matches_a_recorded_ring(tmp_path):
    engine = MoltEngine(
        NamedLLM(reply="fixed text"),
        judge=fixed_judge(),
        iterations=2,
        run_dir=tmp_path,
        seed=5,
    )
    report = engine.run("task")
    manifest = load_run(report.run_id, tmp_path)

    result = replay_ring(manifest, 1, NamedLLM(reply="fixed text"))
    assert result["match"] is True
    assert result["seed"] == 5
    assert result["expected_sha"] == result["actual_sha"]


def test_replay_reports_a_different_output(tmp_path):
    engine = MoltEngine(
        NamedLLM(reply="fixed text"),
        judge=fixed_judge(),
        iterations=1,
        run_dir=tmp_path,
    )
    report = engine.run("task")
    manifest = load_run(report.run_id, tmp_path)

    result = replay_ring(manifest, 1, NamedLLM(reply="other text"))
    assert result["match"] is False


def test_same_model_judge_is_refused():
    with pytest.raises(ValueError, match="self-judged"):
        MoltEngine(NamedLLM("m1"), judge=LLMJudge(NamedLLM("m1")))


def test_same_model_judge_allowed_on_the_record(tmp_path):
    engine = MoltEngine(
        NamedLLM("m1"),
        judge=LLMJudge(NamedLLM("m1")),
        allow_self_judge=True,
        iterations=1,
        run_dir=tmp_path,
    )
    report = engine.run("task")

    assert report.self_judged is True
    loaded = load_run(report.run_id, tmp_path)
    assert loaded.self_judged is True
    assert loaded.allow_self_judge is True


def test_different_model_judge_is_accepted():
    engine = MoltEngine(NamedLLM("m1"), judge=LLMJudge(NamedLLM("m2")), iterations=1)
    assert engine.self_judged is False


def test_dry_run_pair_is_not_refused():
    engine = MoltEngine(DryRunLLM(), judge=LLMJudge(DryRunLLM()), iterations=1)
    assert engine.self_judged is False


def test_engine_accepts_a_backend_without_a_seed_parameter(tmp_path):
    class NoSeed:
        model = "old-client"

        def generate(self, prompt, system=None, max_tokens=1200):
            return "out"

    report = MoltEngine(
        NoSeed(), judge=fixed_judge(), iterations=1, run_dir=tmp_path
    ).run("task")
    assert report.best_output == "out"
    assert load_run(report.run_id, tmp_path).rings[0].seed >= 0
