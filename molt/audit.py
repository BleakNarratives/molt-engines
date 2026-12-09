"""Inventory and de-duplication of MoLT source files.

Adapted from ``molt_audit.py`` (e4eafe3430). The original:

* searched five hardcoded ``/storage/emulated/0`` roots,
* *copied* every match into the folder it was also scanning,
* had no way to say what it found without writing a log to Termux home.

This version takes roots as arguments, copies nothing unless ``stage`` is
asked for, and emits a Markdown report. It also records real syntax status,
which is how the four broken variants in ``molt_staging/`` were found.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence

KEYWORDS = ("molt", "watchdog", "recursive")
SOURCE_SUFFIXES = (".py", ".sh", ".md", ".json", ".toml", ".sql")
EXCLUDE_DIRS = {
    ".git",
    ".molt",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    ".cache",
    ".pytest_cache",
}


@dataclass(frozen=True)
class FileRecord:
    path: Path
    digest: str
    size: int
    mtime: float

    @property
    def name(self) -> str:
        """Bare name, with the hash prefix removed when present."""
        name = self.path.name
        if "__" in name and len(name.split("__", 1)[0]) == 10:
            return name.split("__", 1)[1]
        return name

    @property
    def modified(self) -> str:
        return datetime.fromtimestamp(self.mtime, tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M"
        )

    @property
    def syntax(self) -> str:
        """'ok', 'n/a', or the first syntax error message."""
        if self.path.suffix != ".py":
            return "n/a"
        try:
            source = self.path.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            return f"unreadable: {exc}"
        try:
            # compile() runs the symbol table, so it also catches errors that
            # ast.parse() accepts, e.g. "name used prior to global declaration".
            compile(source, str(self.path), "exec")
        except SyntaxError as exc:
            return f"{type(exc).__name__}: {exc.msg} (line {exc.lineno})"
        except ValueError as exc:
            return f"ValueError: {exc}"
        return "ok"


def sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def scan(
    roots: Sequence[Path | str],
    keywords: Iterable[str] = KEYWORDS,
    suffixes: Iterable[str] = SOURCE_SUFFIXES,
    exclude_dirs: Iterable[str] = EXCLUDE_DIRS,
) -> list[FileRecord]:
    """Find matching files under every root. Unreadable files are skipped."""
    lowered_keywords = tuple(word.lower() for word in keywords)
    allowed_suffixes = tuple(suffixes)
    excluded = set(exclude_dirs)
    records: list[FileRecord] = []
    seen: set[Path] = set()

    for root in roots:
        root_path = Path(root)
        if not root_path.exists():
            continue
        for path in sorted(root_path.rglob("*")):
            if not path.is_file():
                continue
            if excluded & set(path.parts):
                continue
            resolved = path.resolve()
            if resolved in seen:  # overlapping roots must not double-count
                continue
            seen.add(resolved)
            name = path.name.lower()
            if not any(keyword in name for keyword in lowered_keywords):
                continue
            if not name.endswith(allowed_suffixes):
                continue
            try:
                stat = path.stat()
                digest = sha256_file(path)
            except OSError:
                continue
            records.append(
                FileRecord(path=path, digest=digest, size=stat.st_size, mtime=stat.st_mtime)
            )
    return records


def group_by_name(records: Sequence[FileRecord]) -> dict[str, list[FileRecord]]:
    """Group variants of the same script. Newest variant first."""
    groups: dict[str, list[FileRecord]] = {}
    for record in records:
        groups.setdefault(record.name, []).append(record)
    for variants in groups.values():
        variants.sort(key=lambda item: item.mtime, reverse=True)
    return dict(sorted(groups.items()))


def duplicate_groups(records: Sequence[FileRecord]) -> dict[str, list[FileRecord]]:
    """Byte-identical files, grouped by digest."""
    by_digest: dict[str, list[FileRecord]] = {}
    for record in records:
        by_digest.setdefault(record.digest, []).append(record)
    return {digest: rows for digest, rows in by_digest.items() if len(rows) > 1}


def inventory_markdown(records: Sequence[FileRecord], title: str = "MoLT inventory") -> str:
    """Full Markdown report: summary, broken files, variants, duplicates."""
    groups = group_by_name(records)
    duplicates = duplicate_groups(records)
    broken = [record for record in records if record.syntax not in ("ok", "n/a")]
    unique = len({record.digest for record in records})

    lines = [
        f"# {title}",
        "",
        f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        "",
        "## Summary",
        "",
        f"- Files matched: **{len(records)}**",
        f"- Unique contents: **{unique}**",
        f"- Exact duplicate groups: **{len(duplicates)}**",
        f"- Distinct script names: **{len(groups)}**",
        f"- Python files with syntax errors: **{len(broken)}**",
        "",
    ]

    lines.extend(["## Broken Python variants", ""])
    if broken:
        lines.append("| File | Error |")
        lines.append("|---|---|")
        for record in sorted(broken, key=lambda item: str(item.path)):
            lines.append(f"| `{record.path}` | {_escape(record.syntax)} |")
    else:
        lines.append("None found.")
    lines.append("")

    lines.extend(
        [
            "## Variants by name",
            "",
            "Newest first. `ok` / `n/a` / error, from `ast.parse` for `.py` files.",
            "",
            "| Name | Variant | Size | Modified (UTC) | Syntax |",
            "|---|---|---|---|---|",
        ]
    )
    for name, variants in groups.items():
        for index, record in enumerate(variants):
            label = name if index == 0 else ""
            lines.append(
                f"| `{record.name}` | `{record.path}` | {record.size} | "
                f"{record.modified} | {_escape(record.syntax)} |"
            )
    lines.append("")

    lines.extend(["## Exact duplicates", ""])
    if duplicates:
        for digest, rows in duplicates.items():
            lines.append(f"**{digest[:12]}**")
            for record in sorted(rows, key=lambda item: str(item.path)):
                lines.append(f"- `{record.path}`")
            lines.append("")
    else:
        lines.append("None found.")
        lines.append("")

    return "\n".join(lines)


def stage_new(records: Sequence[FileRecord], destination: Path | str) -> list[tuple[Path, Path]]:
    """Copy files whose content is not yet in ``destination``.

    Additive only: existing files are never overwritten, nothing is deleted.
    """
    import shutil

    dest = Path(destination)
    dest.mkdir(parents=True, exist_ok=True)
    known = {
        sha256_file(path)
        for path in dest.iterdir()
        if path.is_file()
    }
    copied: list[tuple[Path, Path]] = []
    for record in records:
        if record.digest in known:
            continue
        target = dest / f"{record.digest[:10]}__{record.path.name}"
        if target.exists():
            continue
        shutil.copy2(record.path, target)
        known.add(record.digest)
        copied.append((record.path, target))
    return copied


def _escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")
