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

ASCII only, on purpose. The banner is a vertical tree: growth, upward.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional, Sequence

from .audit import EXCLUDE_DIRS, sha256_file

DEFAULT_DAYS = 90
MAX_HASH_BYTES = 1_000_000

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
            "counts": self.counts,
            "crumbs": [crumb.as_dict() for crumb in self.crumbs],
        }

    def events(self) -> Iterator[dict[str, Any]]:
        """One event per crumb, then a summary. Ready for an event bus."""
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
) -> CrumbReport:
    """Scan every root and collect the crumbs."""
    if days < 0:
        raise ValueError("days must be zero or more")

    moment = time.time() if now is None else now
    cutoff = moment - days * 86400
    root_paths = [Path(root) for root in roots]
    report = CrumbReport(roots=[str(root) for root in root_paths], days=days)

    digests: dict[str, list[str]] = {}
    seen: set[Path] = set()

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

    for paths in digests.values():
        if len(paths) > 1:
            for path in paths:
                report.crumbs.append(
                    Crumb("duplicate", path, f"same content as {len(paths) - 1} other file(s)")
                )

    report.crumbs.sort(key=lambda crumb: (crumb.kind, crumb.path, crumb.line))
    return report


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


def write_events(report: CrumbReport, path: Path | str) -> int:
    """Append the report as JSON lines. Returns the number of events written."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with target.open("a", encoding="utf-8") as handle:
        for event in report.events():
            handle.write(json.dumps(event, ensure_ascii=True) + "\n")
            written += 1
    return written
