"""Traceback watchdog, including the defects fixed from puter_watchdog.py."""

import io

from molt.watchdog import TracebackWatcher, diagnose, watch

BLOCK = [
    "Traceback (most recent call last):\n",
    '  File "app.py", line 3, in <module>\n',
    "    import pandas\n",
    "ModuleNotFoundError: No module named 'pandas'\n",
]


def test_passes_through_and_explains():
    watcher = TracebackWatcher()
    emitted = []
    for line in BLOCK:
        emitted.extend(watcher.feed(line))

    joined = "".join(emitted)
    assert "ModuleNotFoundError" in joined
    assert "pip install pandas" in joined


def test_non_traceback_lines_pass_unchanged():
    watcher = TracebackWatcher()
    assert watcher.feed("hello\n") == ["hello\n"]
    assert watcher.capturing is False


def test_block_open_at_end_of_stream_is_flushed():
    """The original watchdog never diagnosed a block with no trailing line."""
    watcher = TracebackWatcher()
    watcher.feed(BLOCK[0])
    watcher.feed(BLOCK[1])
    watcher.feed(BLOCK[2])
    trailing = watcher.flush()
    assert any("traceback explained" in line for line in trailing)


def test_watch_reassembles_stream():
    out = io.StringIO()
    written = watch(iter(BLOCK), out)
    text = out.getvalue()
    assert written > len(BLOCK)
    assert text.startswith("Traceback (most recent call last):")
    assert "pip install pandas" in text


def test_explain_can_be_disabled():
    out = io.StringIO()
    watch(iter(BLOCK), out, explain=False)
    assert "molt-watchdog" not in out.getvalue()


def test_diagnose_known_failures():
    assert "path does not exist" in " ".join(
        diagnose("FileNotFoundError: [Errno 2] No such file or directory: 'x.py'")
    )
    assert "undefined name" in " ".join(
        diagnose("NameError: name 'os' is not defined")
    )
    assert "service unreachable" in " ".join(diagnose("Connection refused"))
    assert "syntax error" in " ".join(diagnose("SyntaxError: invalid syntax"))
    assert "unhandled exception" in " ".join(diagnose("WeirdProblem: boom"))


def test_diagnose_unquoted_module_name():
    joined = " ".join(diagnose("ModuleNotFoundError: No module named yaml"))
    assert "pip install yaml" in joined


def test_diagnose_empty_input():
    assert diagnose("") == []
    assert diagnose("   \n") == []


def test_second_traceback_after_first_is_captured():
    watcher = TracebackWatcher()
    for line in BLOCK:
        watcher.feed(line)
    watcher.feed("normal output\n")
    watcher.feed(BLOCK[0])
    assert watcher.capturing is True
