"""Score parsing and heuristic fallback."""

from molt.scoring import LLMJudge, heuristic_score, parse_score


def test_parse_plain_json():
    score, reasoning = parse_score('{"score": 0.82, "reasoning": "solid"}')
    assert score == 0.82
    assert reasoning == "solid"


def test_parse_fenced_json_with_prose():
    reply = 'Here is my answer:\n```json\n{"score": 0.4, "reasoning": "vague"}\n```'
    score, _ = parse_score(reply)
    assert score == 0.4


def test_parse_key_value_and_percent():
    assert parse_score("score: 0.7")[0] == 0.7
    assert parse_score("I give this 85%")[0] == 0.85


def test_parse_percent_style_integer_key():
    score, _ = parse_score('{"score": 90}')
    assert score == 0.9


def test_parse_clamps_out_of_range():
    assert parse_score('{"score": 1.7}')[0] == 1.0


def test_parse_failure_returns_none():
    score, reasoning = parse_score("no numbers here at all")
    assert score is None
    assert reasoning == ""


def test_heuristic_prefers_structured_output():
    weak, _ = heuristic_score("improve this python parser", "ok")
    strong, _ = heuristic_score(
        "improve this python parser",
        "def parse(text):\n    # tokenise the parser input\n    import re\n"
        "    return re.findall(r'\\w+', text)\n",
    )
    assert strong > weak


def test_heuristic_flags_repeat_of_best():
    text = "def f():\n    return 1\n\n# parser improvement notes\nmore text here"
    plain, _ = heuristic_score("parser improvement", text)
    repeated, _ = heuristic_score("parser improvement", text, previous_best=text)
    assert repeated < plain


def test_judge_falls_back_when_reply_is_garbage():
    class BadJudgeLLM:
        def generate(self, prompt, system=None, max_tokens=1200):
            return "I refuse to give a number."

    judge = LLMJudge(BadJudgeLLM())
    score, reasoning = judge("task about parsers", "def f():\n    return 1\n\nok")
    assert 0.0 <= score <= 1.0
    assert "unparseable" in reasoning


def test_judge_survives_backend_error():
    class BrokenLLM:
        def generate(self, prompt, system=None, max_tokens=1200):
            raise RuntimeError("connection reset")

    score, reasoning = LLMJudge(BrokenLLM())("task", "some output text")
    assert 0.0 <= score <= 1.0
    assert "judge call failed" in reasoning
