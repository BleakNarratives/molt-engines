"""ButtsCorp shell prompt snippet."""

from molt.prompt import MARK, mark_line, ps1_snippet


def test_snippet_sets_ps1_with_the_mark():
    text = ps1_snippet()
    assert "PS1=" in text
    assert f"[{MARK}]" in text
    assert "__butts_branch" in text
    assert "git branch --show-current" in text
    assert text.endswith("\n")


def test_plain_snippet_has_no_escape_codes():
    text = ps1_snippet(color=False)
    assert "\\e[" not in text
    assert f"[{MARK}]" in text


def test_mark_can_be_changed():
    assert "MOLT" in ps1_snippet(mark="MOLT")


def test_quote_in_mark_is_stripped():
    text = ps1_snippet(mark="bad'quote")
    assert "badquote" in text


def test_mark_line_is_short_and_ascii():
    line = mark_line()
    assert line == "[BUTTSCORP]"
    assert line.isascii()
