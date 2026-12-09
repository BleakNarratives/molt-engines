"""Prompt forking: template fill, tolerant parsing, log baselines."""

import json

import pytest

from molt.fork import (
    BASELINE_TOKEN,
    PromptForker,
    ForkError,
    baseline_from_log,
    parse_fork_data,
    report_from_data,
)
from molt.memory import ImprovementMemory

GOOD = {
    "core_capability": "Turn one prompt into several directions.",
    "primary_intent": "Explore the prompt space.",
    "main_mechanism": "Rewrite the parent around a new dimension.",
    "expansion_opportunities": ["evaluation", "teaching"],
    "forks": [
        {
            "name": "Beginner Walkthrough",
            "type": "Audience",
            "concept": "Teach the parent to a beginner.",
            "difference": "Adds definitions and examples.",
            "best_for": "New users.",
            "framework": "none",
            "audience": "beginner",
            "output_format": "guide",
            "prompt": "Explain and apply the parent prompt, assuming no prior knowledge.",
            "score": 9,
        },
        {
            "name": "Red Team Review",
            "type": "Objection",
            "concept": "Attack the parent prompt's weak points.",
            "difference": "Looks for failure modes instead of output.",
            "best_for": "Review before release.",
            "framework": "Red Teaming",
            "audience": "expert",
            "output_format": "checklist",
            "prompt": "List the ways the parent prompt fails, with fixes.",
            "score": 7,
        },
    ],
    "top_five": ["Beginner Walkthrough"],
    "most_unexpected": {"name": "Red Team Review", "why": "Inverts the goal."},
    "evolution_path": ["baseline", "beginner", "expert"],
}


class FakeLLM:
    model = "fake-model"

    def __init__(self, reply):
        self.reply = reply
        self.prompts = []
        self.systems = []

    def generate(self, prompt, system=None, max_tokens=1200):
        self.prompts.append(prompt)
        self.systems.append(system)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_build_fills_every_placeholder():
    forker = PromptForker(FakeLLM("x"))
    prompt = forker.build("Write a parser.", n=3, topic="compilers", audience="experts")

    assert "Write a parser." in prompt
    assert "compilers" in prompt
    assert "experts" in prompt
    assert "3" in prompt
    assert BASELINE_TOKEN not in prompt
    # The output placeholder belongs to the model, not to the substitution.
    assert "[[ONE SENTENCE]]" in prompt


def test_build_uses_defaults_for_empty_options():
    prompt = PromptForker(FakeLLM("x")).build("task", n=2)
    assert "choose the domains" in prompt
    assert "vary the audience" in prompt


def test_build_rejects_empty_baseline():
    with pytest.raises(ForkError):
        PromptForker(FakeLLM("x")).build("   ")


def test_build_reports_missing_placeholders(tmp_path):
    path = tmp_path / "prompt.md"
    path.write_text("no placeholders here", encoding="utf-8")
    with pytest.raises(ForkError) as excinfo:
        PromptForker(FakeLLM("x"), prompt_path=path).build("task")
    assert "placeholders" in str(excinfo.value)


def test_parse_fenced_json():
    reply = "Here you go:\n```json\n" + json.dumps(GOOD) + "\n```"
    assert parse_fork_data(reply)["core_capability"] == GOOD["core_capability"]


def test_parse_plain_and_prose_wrapped_json():
    assert parse_fork_data(json.dumps(GOOD))["forks"]
    wrapped = "Sure. " + json.dumps(GOOD) + " Done."
    assert len(parse_fork_data(wrapped)["forks"]) == 2


def test_parse_rejects_garbage():
    with pytest.raises(ForkError):
        parse_fork_data("definitely not json")
    with pytest.raises(ForkError):
        parse_fork_data("")


def test_report_coerces_scores_and_drops_promptless_forks():
    data = {
        "forks": [
            {"name": "Keep", "prompt": "do it", "score": "8"},
            {"name": "Drop me", "score": 9},
            "not a dict",
        ]
    }
    report = report_from_data(data, baseline="parent")
    assert [fork.name for fork in report.forks] == ["Keep"]
    assert report.forks[0].score == 8.0
    assert report.baseline == "parent"


def test_report_raises_when_no_usable_forks():
    with pytest.raises(ForkError):
        report_from_data({"forks": [{"name": "no prompt"}]})


def test_scores_are_clamped_to_one_to_ten():
    report = report_from_data({"forks": [{"name": "a", "prompt": "p", "score": 44}]})
    assert report.forks[0].score == 10.0


def test_top_five_ignores_unknown_names_and_falls_back():
    data = {"forks": [{"name": "a", "prompt": "p", "score": 3},
                      {"name": "b", "prompt": "p", "score": 9}],
            "top_five": ["ghost"]}
    report = report_from_data(data)
    assert report.top_five == ["b", "a"]


def test_most_unexpected_dict_is_flattened():
    report = report_from_data(GOOD)
    assert report.most_unexpected == "Red Team Review — Inverts the goal."


def test_generate_returns_report_and_sends_prompt():
    llm = FakeLLM(json.dumps(GOOD))
    report = PromptForker(llm).generate("parent task", n=2)

    assert len(report.forks) == 2
    assert report.model == "fake-model"
    assert "parent task" in llm.prompts[0]


def test_persona_is_sent_as_the_system_prompt():
    llm = FakeLLM(json.dumps(GOOD))
    PromptForker(llm, persona="You are Mike's helper.").generate("parent", n=2)
    assert llm.systems[0] == "You are Mike's helper."


def test_no_persona_sends_no_system_prompt():
    llm = FakeLLM(json.dumps(GOOD))
    PromptForker(llm).generate("parent", n=2)
    assert llm.systems[0] is None


def test_generate_wraps_backend_failure():
    with pytest.raises(ForkError) as excinfo:
        PromptForker(FakeLLM(RuntimeError("offline"))).generate("parent")
    assert "model call failed" in str(excinfo.value)


def test_markdown_contains_every_fork_prompt():
    report = PromptForker(FakeLLM(json.dumps(GOOD))).generate("parent")
    text = report.markdown()
    for fork in report.forks:
        assert fork.name in text
        assert fork.prompt in text
    assert "## Top five" in text


def write_log(path, rows):
    memory = ImprovementMemory(path)
    for row in rows:
        memory.store(row["task"], {"score": row["score"], "reasoning": "", "output": "x"})
    return memory


def test_baseline_from_log_picks_highest_score(tmp_path):
    memory = write_log(tmp_path / "m.jsonl", [
        {"task": "weak idea", "score": 0.2},
        {"task": "strong idea", "score": 0.9},
    ])
    baseline, entry = baseline_from_log(memory)
    assert baseline == "strong idea"
    assert entry["score"] == 0.9


def test_baseline_from_log_selector_matches_text(tmp_path):
    memory = write_log(tmp_path / "m.jsonl", [
        {"task": "improve the parser", "score": 0.9},
        {"task": "write the docs", "score": 0.4},
    ])
    baseline, _ = baseline_from_log(memory, "docs")
    assert baseline == "write the docs"


def test_baseline_from_log_without_entries_raises(tmp_path):
    memory = ImprovementMemory(tmp_path / "empty.jsonl")
    with pytest.raises(ForkError) as excinfo:
        baseline_from_log(memory)
    assert "no logged task" in str(excinfo.value)
