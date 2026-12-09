"""A shell prompt with the ButtsCorp mark.

This prints a snippet. It never edits your shell files. Source it or paste it
into your own rc file:

    python -m molt prompt >> ~/.bashrc

The prompt shows the working directory and the current git branch. It does not
start a scan on every command: that would make every Enter slower.
"""

from __future__ import annotations

MARK = "BUTTSCORP"
BRANCH_FN = "__butts_branch"


def ps1_snippet(color: bool = True, mark: str = MARK) -> str:
    """Return a bash snippet that sets PS1. Ends with a newline."""
    safe_mark = (mark or MARK).replace("'", "")
    if color:
        body = (
            f"PS1='\\[\\e[1;32m\\][{safe_mark}]\\[\\e[0m\\] \\w"
            f"\\[\\e[0;36m\\]$({BRANCH_FN})\\[\\e[0m\\] \\$ '\n"
        )
    else:
        body = f"PS1='[{safe_mark}] \\w$({BRANCH_FN}) \\$ '\n"

    return (
        "# ButtsCorp prompt. Source this, or paste it into ~/.bashrc.\n"
        f"{BRANCH_FN}() {{ git branch --show-current 2>/dev/null | sed 's/^/ [/;s/$/]/'; }}\n"
        + body
    )


def mark_line(mark: str = MARK) -> str:
    """A one-line header for scripts that want the mark without PS1 syntax."""
    return f"[{mark}]"
