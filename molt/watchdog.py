"""Traceback watchdog.

Reads a stream line by line, passes every line through unchanged, and adds a
short diagnosis after each Python traceback.

Source: the 2026-11-05 ``puter_watchdog.py`` (038bf8c0cb), which could not
run at all — the traceback branch had an extra indent level (line 54), so the
module raised ``IndentationError`` on import. Two further defects are fixed
here:

* A block that ended without a following line was never diagnosed, because the
  flush only happened inside the loop.
* The capture buffer matched ``"Error" not in line``, so any continuation line
  that merely mentioned "Error" kept the block open.
"""

from __future__ import annotations

import re
import sys
from typing import Iterable, Optional, TextIO

TRACEBACK_HEADER = "Traceback (most recent call last):"
ANNOTATION_PREFIX = "[molt-watchdog]"

# "ModuleNotFoundError: No module named 'x'" and friends, at column zero.
_TERMINAL_LINE = re.compile(
    r"^[A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning|Failure)\b.*:"
)

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        # Quoted in most tracebacks, unquoted when the name is a package path.
        re.compile(r"No module named '?([\w.\-]+)'?"),
        "missing dependency -> pip install {0}  (or fix PYTHONPATH)",
    ),
    (
        re.compile(r"No such file or directory: '([^']+)'"),
        "path does not exist -> check the file, or mkdir -p {0}",
    ),
    (
        re.compile(r"Permission denied: '([^']+)'"),
        "permission denied -> chmod u+rw {0}, or run as the file owner",
    ),
    (
        re.compile(r"KeyError: '([^']+)'"),
        "missing dict key '{0}' -> use .get('{0}', default) or check the input",
    ),
    (
        re.compile(r"NameError: name '([^']+)' is not defined"),
        "undefined name '{0}' -> add the import or initialise it first",
    ),
    (
        re.compile(r"Connection refused|Max retries exceeded|timed out"),
        "service unreachable -> start the backend (e.g. ollama serve) and retry",
    ),
    (
        re.compile(r"^SyntaxError: (.+)$", re.MULTILINE),
        "syntax error: {0} -> run python -m py_compile on the file",
    ),
)


def diagnose(block: str) -> list[str]:
    """Explain one traceback block. Returns printable lines, possibly empty."""
    if not block or not block.strip():
        return []

    findings: list[str] = []
    for pattern, template in _PATTERNS:
        match = pattern.search(block)
        if match:
            fix = template.format(*match.groups()) if match.groups() else template
            findings.append(fix)
            break

    if not findings:
        findings.append("unhandled exception -> read the last frame, check the variable state")

    header = f"{ANNOTATION_PREFIX} traceback explained"
    lines = ["", header]
    lines.extend(f"  {item}" for item in findings)
    lines.append("")
    return lines


class TracebackWatcher:
    """State machine for one stream. Feed lines, emit what to print."""

    def __init__(self, explain: bool = True) -> None:
        self.explain = explain
        self._buffer: list[str] = []
        self._capturing = False

    @property
    def capturing(self) -> bool:
        return self._capturing

    def feed(self, line: str) -> list[str]:
        """Handle one line. The line itself is always echoed first."""
        out = [line]
        stripped = line.rstrip("\n")

        if not self._capturing:
            if TRACEBACK_HEADER in stripped:
                self._capturing = True
                self._buffer = [stripped]
            return out

        self._buffer.append(stripped)
        if _TERMINAL_LINE.match(stripped):
            out.extend(self._finish())
        return out

    def flush(self) -> list[str]:
        """End of stream. Diagnose a block that is still open."""
        if not self._capturing:
            return []
        return self._finish()

    def _finish(self) -> list[str]:
        block = "\n".join(self._buffer)
        self._buffer = []
        self._capturing = False
        return diagnose(block) if self.explain else []


def watch(stream: Iterable[str], out: TextIO, explain: bool = True) -> int:
    """Filter a stream until it ends. Returns the number of lines written."""
    watcher = TracebackWatcher(explain=explain)
    written = 0
    try:
        for line in stream:
            for item in watcher.feed(line):
                out.write(item if item.endswith("\n") else item + "\n")
                written += 1
        for item in watcher.flush():
            out.write(item if item.endswith("\n") else item + "\n")
            written += 1
        out.flush()
    except KeyboardInterrupt:
        out.write(f"\n{ANNOTATION_PREFIX} stopped\n")
        out.flush()
    return written


def main(argv: Optional[list[str]] = None) -> int:
    """``python -m molt.watchdog [--no-explain]`` reading stdin."""
    args = list(sys.argv[1:] if argv is None else argv)
    explain = "--no-explain" not in args
    watch(sys.stdin, sys.stdout, explain=explain)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
