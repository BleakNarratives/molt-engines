"""Engine loop: selection, resilience, memory."""

import pytest

from molt.engine import MoltEngine, build_improve_prompt
from molt.llm import LLMError
from molt.memory import ImprovementMemory


class ScriptedLLM:
    """Replies in order. A string raises nothing; an Exception is raised."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []
        self.systems = []

    def generate(self, prompt, system=None, max_tokens=1200):
        self.prompts.append(prompt)
        self.systems.append(system)
        reply = self.replies.pop(0) if self.replies else "extra output"
        if isinstance(reply, Exception):
            raise reply
        return reply


def fixed_judge(scores):
    """Judge that returns scores in order, then the last one."""
    remaining = list(scores)

    def judge(task, output, previous_best=None):
        score = remaining.pop(0) if remaining else scores[-1]
        return score, f"score {score}"

    return judge


def test_keeps_highest_scoring_attempt():
    llm = ScriptedLLM(["first attempt", "second attempt", "third attempt"])
    engine = MoltEngine(llm, judge=fixed_judge([0.3, 0.8, 0.5]), iterations=3)
    report = engine.run("write a parser")

    assert report.best_score == 0.8
    assert report.best_output == "second attempt"
    assert report.improvements == 2
    assert [attempt.score for attempt in report.attempts] == [0.3, 0.8, 0.5]


def test_first_attempt_is_kept_even_at_zero():
    llm = ScriptedLLM(["zero score output"])
    report = MoltEngine(llm, judge=fixed_judge([0.0]), iterations=1).run("task")
    assert report.best_output == "zero score output"
    assert report.best_score == 0.0


def test_backend_failures_stop_the_run_cleanly():
    llm = ScriptedLLM([LLMError("down"), LLMError("still down"), "never reached"])
    report = MoltEngine(llm, iterations=5).run("task")

    assert report.attempts == []
    assert len(report.errors) == 3
    assert "consecutive backend failures" in report.errors[-1]


def test_single_failure_then_success_recovers():
    llm = ScriptedLLM([LLMError("blip"), "recovered output"])
    report = MoltEngine(llm, judge=fixed_judge([0.6]), iterations=2).run("task")
    assert report.best_output == "recovered output"
    assert any("blip" in error for error in report.errors)


def test_min_delta_blocks_small_gains():
    llm = ScriptedLLM(["a", "b", "c"])
    engine = MoltEngine(llm, judge=fixed_judge([0.5, 0.55, 0.8]), iterations=3, min_delta=0.1)
    report = engine.run("task")
    assert report.best_score == 0.8
    assert report.best_output == "c"


def test_memory_records_only_accepted_attempts(tmp_path):
    memory = ImprovementMemory(tmp_path / "improvements.jsonl")
    llm = ScriptedLLM(["weak", "strong", "weaker"])
    engine = MoltEngine(llm, judge=fixed_judge([0.2, 0.9, 0.1]), memory=memory, iterations=3)
    engine.run("refactor the loop")

    entries = memory.entries()
    assert [entry["score"] for entry in entries] == [0.2, 0.9]
    best = memory.best("refactor the loop")
    assert best is not None and best["score"] == 0.9


def test_memory_survives_corrupt_lines(tmp_path):
    path = tmp_path / "improvements.jsonl"
    path.write_text('{"score": 0.4, "task_key": "x"}\nnot json\n', encoding="utf-8")
    memory = ImprovementMemory(path)
    assert len(memory.entries()) == 1


def test_empty_task_is_rejected():
    with pytest.raises(ValueError):
        MoltEngine(ScriptedLLM(["x"])).run("   ")


def test_prompt_includes_previous_attempts():
    llm = ScriptedLLM(["one", "two"])
    MoltEngine(llm, judge=fixed_judge([0.1, 0.9]), iterations=2).run("task text")
    assert "This is the first attempt" in llm.prompts[0]
    assert "Attempt 1" in llm.prompts[1]
    assert "one" in llm.prompts[1]


def test_prompt_builder_trims_to_last_two():
    llm = ScriptedLLM(["a", "b", "c"])
    engine = MoltEngine(llm, judge=fixed_judge([0.1, 0.2, 0.3]), iterations=3)
    report = engine.run("task")
    prompt = build_improve_prompt("task", report.attempts)
    assert "Attempt 1" not in prompt
    assert "Attempt 2" in prompt and "Attempt 3" in prompt


def test_persona_rides_on_the_generation_pass():
    llm = ScriptedLLM(["out"])
    engine = MoltEngine(llm, judge=fixed_judge([0.5]), iterations=1,
                        persona="You are Mike's Esoteric Helper.")
    engine.run("explain entanglement")

    assert engine.system_prompt.startswith("You are Mike's Esoteric Helper.")
    assert "recursive improvement engine" in engine.system_prompt
    assert llm.systems[0] == engine.system_prompt


def test_no_persona_uses_the_plain_instructions():
    llm = ScriptedLLM(["out"])
    MoltEngine(llm, judge=fixed_judge([0.5]), iterations=1).run("task")
    assert llm.systems[0].startswith("You are MoLT")
    assert "Mike's" not in llm.systems[0]


def test_report_serialises_to_json_safe_dict():
    report = MoltEngine(
        ScriptedLLM(["out"]), judge=fixed_judge([0.42]), iterations=1
    ).run("task")
    data = report.as_dict()
    assert data["best_score"] == 0.42
    assert data["attempts"][0]["output"] == "out"
    assert data["ok"] is True
