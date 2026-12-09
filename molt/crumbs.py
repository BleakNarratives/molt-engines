"""Crumb catcher: finds the stale things in a codebase.

Named for the job: it sits under the work and catches what falls off.

It reports five kinds of crumb:

* ``stale_file``     not modified in N days
* ``marker``         TODO / FIXME / XXX / HACK, with a line number
* ``device_path``    a path that will not exist on another device
* ``duplicate``      two or more files with the same content
* ``broken_syntax``  a Python file that does not compile

Portable by design: roots are arguments, no device path is baked in, and the
report can be written as JSON lines so an event bus can read it.

Three things turn a report into a hand-off:

* **Attention.** With a touch log, it flags files the swarm stopped returning
to, not just old files. That is the recency-bias signal: age is not the same
as neglect.
* **Proposals.** The worst findings become `molt.proposal` records that name a
path and a reason. `molt run --from-crumbs` turns one into a task.
* **Raters.** `--rater NAME=CMD` runs an outside tool (Dangle, for example),
reads one JSON object per line from it, and folds the findings in.

ASCII only, on purpose. The banner is a vertical tree: growth, upward.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional, Sequence

from .audit import EXCLUDE_DIRS, sha256_file

DEFAULT_DAYS = 90
DEFAULT_ABANDONED_DAYS = 180
MAX_HASH_BYTES = 1_000_000
RATER_TIMEOUT = 30

TEXT_SUFFIXES = (
    ".py", ".sh", ".md", ".json", ".toml", ".sql", ".txt", ".cfg", ".ini",
    ".js", ".ts", ".rs", ".c", ".h", ".yaml", ".yml",
)

MARKERS = ("TODO", "FIXME", "XXX", "HACK")

# Absolute paths that only work on the machine they were written on.
DEVICE_PATHS = (
    "/storage/emulated/0",
    "/data/data/com.termux",
    "/sdcard/",
)

# Device paths only matter in code. A path in a README is documentation.
CODE_SUFFIXES = (".py", ".sh", ".rs", ".js", ".ts", ".c", ".h", ".yaml", ".yml")

# A real marker sits in a comment. Prose that names the word is not a marker.
_MARKER_PATTERN = re.compile(
    r"(?:#|//|/\*|\*|--)\s*(" + "|".join(MARKERS) + r")\b"
    r"|^\s*(" + "|".join(MARKERS) + r")\b"
)
_EVENT_TYPE = "molt.crumb"
_SUMMARY_TYPE = "molt.crumb_summary"
_PROPOSAL_TYPE = "molt.proposal"

# Lower is more urgent. External raters sit with the structural findings.
PRIORITY = {
    "broken_syntax": 1,
    "stale_file": 2,
    "overlooked": 2,
    "duplicate": 4,
    "device_path": 5,
    "marker": 6,
}


@dataclass(frozen=True)
class Crumb:
    """One stale thing."""

    kind: str
    path: str
    detail: str
    line: int = 0

    @property
    def location(self) -> str:
        return f"{self.path}:{self.line}" if self.line else self.path

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "path": self.path,
            "line": self.line,
            "detail": self.detail,
        }


@dataclass
class CrumbReport:
    """Everything one scan found."""

    roots: list[str] = field(default_factory=list)
    scanned: int = 0
    days: int = DEFAULT_DAYS
    crumbs: list[Crumb] = field(default_factory=list)
    attention_days: int = 0
    rater_notes: list[str] = field(default_factory=list)

    @property
    def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for crumb in self.crumbs:
            result[crumb.kind] = result.get(crumb.kind, 0) + 1
        return dict(sorted(result.items()))

    @property
    def clean(self) -> bool:
        return not self.crumbs

    def as_dict(self) -> dict[str, Any]:
        return {
            "roots": self.roots,
            "scanned": self.scanned,
            "days": self.days,
            "attention_days": self.attention_days,
            "counts": self.counts,
            "proposals": self.proposals(),
            "rater_notes": self.rater_notes,
            "crumbs": [crumb.as_dict() for crumb in self.crumbs],
        }

    def proposals(self, limit: int = 5) -> list[dict[str, Any]]:
        """The findings worth acting on, one per path, most urgent first."""
        best: dict[str, tuple[int, Crumb]] = {}
        for crumb in self.crumbs:
            rank = PRIORITY.get(crumb.kind, 3 if crumb.kind.startswith("rater:") else 5)
            current = best.get(crumb.path)
            if current is None or rank < current[0]:
                best[crumb.path] = (rank, crumb)

        ordered = sorted(best.values(), key=lambda item: (item[0], item[1].path))
        chosen = ordered[: max(0, int(limit))]
        return [
            {
                "type": _PROPOSAL_TYPE,
                "path": crumb.path,
                "kind": crumb.kind,
                "reason": f"{crumb.kind}: {crumb.detail}",
                "priority": rank,
                "action": "repair" if crumb.kind == "broken_syntax" else "improve",
            }
            for rank, crumb in chosen
        ]

    def events(self, include_proposals: bool = True) -> Iterator[dict[str, Any]]:
        """Crumbs, then proposals, then a summary. Ready for an event bus."""
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for crumb in self.crumbs:
            yield {
                "type": _EVENT_TYPE,
                "kind": crumb.kind,
                "path": crumb.path,
                "line": crumb.line,
                "detail": crumb.detail,
                "ts": stamp,
            }
        if include_proposals:
            for proposal in self.proposals():
                yield {**proposal, "ts": stamp}
        yield {
            "type": _SUMMARY_TYPE,
            "roots": self.roots,
            "scanned": self.scanned,
            "days": self.days,
            "counts": self.counts,
            "ts": stamp,
        }

    def text(self) -> str:
        lines = _banner(len(self.crumbs), self.scanned, self.days)
        if self.rater_notes:
            lines.append("")
            lines.append("rater notes")
            lines.extend(f"  {note}" for note in self.rater_notes)

        if self.clean:
            lines.append("nothing stale. clean sweep.")
            return "\n".join(lines)

        lines.append("")
        for kind, count in self.counts.items():
            lines.append(f"{kind} ({count})")
            for crumb in self.crumbs:
                if crumb.kind != kind:
                    continue
                lines.append(f"  {crumb.location}  {crumb.detail}")
            lines.append("")
        return "\n".join(lines)


def scan_crumbs(
    roots: Sequence[Path | str] = (".",),
    days: int = DEFAULT_DAYS,
    now: Optional[float] = None,
    touches: Optional[dict[str, float]] = None,
    abandoned_days: int = DEFAULT_ABANDONED_DAYS,
) -> CrumbReport:
    """Scan every root and collect the crumbs.

    ``touches`` maps a path (or a file name) to the last time an agent or a
    person worked on it. With a touch log, files the swarm stopped returning
    to are labelled ``overlooked``.
    """
    if days < 0:
        raise ValueError("days must be zero or more")
    if abandoned_days < 0:
        raise ValueError("abandoned_days must be zero or more")

    moment = time.time() if now is None else now
    cutoff = moment - days * 86400
    root_paths = [Path(root) for root in roots]
    report = CrumbReport(roots=[str(root) for root in root_paths], days=days)

    digests: dict[str, list[str]] = {}
    seen: set[Path] = set()
    scanned_paths: list[str] = []
    report.attention_days = abandoned_days if touches else 0

    for root in root_paths:
        if not root.exists():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file() or EXCLUDE_DIRS & set(path.parts):
                continue
            resolved = path.resolve()
            if resolved in seen:  # overlapping roots must not double count
                continue
            seen.add(resolved)
            report.scanned += 1
            scanned_paths.append(str(path))

            try:
                stat = path.stat()
            except OSError:
                continue

            if stat.st_mtime < cutoff:
                report.crumbs.append(
                    Crumb("stale_file", str(path), f"not modified in {days}+ days")
                )

            if stat.st_size <= MAX_HASH_BYTES:
                try:
                    digests.setdefault(sha256_file(path), []).append(str(path))
                except OSError:
                    pass

            if path.suffix.lower() in TEXT_SUFFIXES:
                _text_crumbs(path, report.crumbs)

    if touches:
        _attention_crumbs(scanned_paths, touches, abandoned_days, report)

    for paths in digests.values():
        if len(paths) > 1:
            for path in paths:
                report.crumbs.append(
                    Crumb("duplicate", path, f"same content as {len(paths) - 1} other file(s)")
                )

    report.crumbs.sort(key=lambda crumb: (crumb.kind, crumb.path, crumb.line))
    return report


def _attention_crumbs(
    scanned_paths: Sequence[str],
    touches: dict[str, float],
    abandoned_days: int,
    report: CrumbReport,
) -> None:
    """Flag files the swarm has not returned to lately.

    The window is measured from the newest touch in the log, not from today,
    so an idle week does not turn the whole tree red.
    """
    if not touches:
        return
    latest = max(touches.values())
    cutoff = latest - abandoned_days * 86400

    for path in scanned_paths:
        last = touches.get(path)
        if last is None:
            last = touches.get(Path(path).name)
        if last is None or last >= cutoff:
            continue
        gap = int((latest - last) // 86400)
        report.crumbs.append(
            Crumb(
                "overlooked",
                path,
                f"last touch {gap} days before the newest log entry",
            )
        )


def load_touches(path: Path | str) -> dict[str, float]:
    """Read a JSON-lines touch log: one object per line with a path and a time.

    Accepts ``path`` or ``file`` for the location, and ``ts``, ``timestamp`` or
    ``time`` for the moment (ISO 8601 or epoch seconds).
    """
    source = Path(path)
    text = source.read_text(encoding="utf-8", errors="ignore")
    touches: dict[str, float] = {}

    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        location = row.get("path") or row.get("file")
        moment = _timestamp(row.get("ts") or row.get("timestamp") or row.get("time"))
        if not location or moment is None:
            continue
        key = str(location)
        touches[key] = max(touches.get(key, 0.0), moment)
        touches.setdefault(Path(key).name, moment)
    return touches


def _timestamp(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return None


def run_raters(
    specs: Sequence[str],
    timeout: int = RATER_TIMEOUT,
) -> tuple[list[Crumb], list[str]]:
    """Run outside checkers and fold their findings in.

    A spec is ``name=command``. The command runs through the shell and must
    print one JSON object per line: ``{"path": ..., "detail": ..., "line": 0}``.
    A failing rater becomes a note, never a crash.
    """
    crumbs: list[Crumb] = []
    notes: list[str] = []

    for spec in specs:
        if "=" not in spec:
            notes.append(f"bad rater spec (want name=command): {spec}")
            continue
        name, command = spec.split("=", 1)
        name = name.strip() or "rater"
        try:
            result = subprocess.run(
                command.strip(),
                shell=True,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            notes.append(f"{name}: timed out after {timeout}s")
            continue
        except OSError as exc:
            notes.append(f"{name}: could not run ({exc})")
            continue

        if result.returncode != 0:
            detail = (result.stderr or "").strip().splitlines()
            tail = detail[-1][:140] if detail else "no stderr"
            notes.append(f"{name}: exit {result.returncode} ({tail})")

        for line in (result.stdout or "").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                notes.append(f"{name}: skipped a line that is not JSON")
                continue
            if not isinstance(row, dict):
                continue
            location = row.get("path") or row.get("file")
            if not location:
                continue
            try:
                number = int(row.get("line") or 0)
            except (TypeError, ValueError):
                number = 0
            detail = str(row.get("detail") or row.get("message") or row.get("kind") or "flagged")
            crumbs.append(Crumb(f"rater:{name}", str(location), detail, number))

    return crumbs, notes


def proposal_task(
    report: CrumbReport,
    limit: int = 1,
) -> Optional[tuple[str, str]]:
    """Turn the top proposal into a MoLT task. Returns (path, task) or None."""
    proposals = report.proposals(limit)
    if not proposals:
        return None
    top = proposals[0]
    path = Path(top["path"])
    if not path.is_file():
        return None
    body = path.read_text(encoding="utf-8", errors="ignore")[:4000]
    task = (
        f"Improve this file. The crumb catcher flagged it as {top['reason']}.\n"
        f"Return a better working version with the same purpose.\n\n{body}"
    )
    return str(path), task


def _text_crumbs(path: Path, out: list[Crumb]) -> None:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return

    suffix = path.suffix.lower()
    for number, line in enumerate(text.splitlines(), 1):
        match = _MARKER_PATTERN.search(line)
        if match:
            marker = match.group(1) or match.group(2)
            out.append(
                Crumb("marker", str(path), f"{marker}: {line.strip()[:120]}", number)
            )
        if suffix in CODE_SUFFIXES:
            for device in DEVICE_PATHS:
                if device in line:
                    out.append(
                        Crumb(
                            "device_path",
                            str(path),
                            f"{device} will not exist on another device",
                            number,
                        )
                    )
                    break

    if suffix == ".py":
        try:
            compile(text, str(path), "exec")
        except SyntaxError as exc:
            out.append(
                Crumb(
                    "broken_syntax",
                    str(path),
                    f"{type(exc).__name__}: {exc.msg}",
                    exc.lineno or 0,
                )
            )


def _banner(crumbs: int, files: int, days: int) -> list[str]:
    """Vertical tree, ASCII only: growth and upward movement."""
    return [
        "        |",
        "       /|\\",
        "      / | \\",
        "     /  |  \\   MoLT crumb catcher",
        f"    /___|___\\  crumbs: {crumbs} | files: {files} | stale after {days} days",
    ]


def write_events(
    report: CrumbReport,
    path: Path | str,
    include_proposals: bool = True,
) -> int:
    """Append the report as JSON lines. Returns the number of events written."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with target.open("a", encoding="utf-8") as handle:
        for event in report.events(include_proposals=include_proposals):
            handle.write(json.dumps(event, ensure_ascii=True) + "\n")
            written += 1
    return written
