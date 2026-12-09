"""Snapshots: capture files before a change, put them back if it goes wrong.

A snapshot is a zip plus a manifest. The manifest records the path, the
SHA-256 and the size of every file, so a restore can tell you what changed
before it touches anything.

Rules, on purpose:

* restore is a **dry run** unless you ask for ``apply``;
* a file that changed since the snapshot is **blocked**, not overwritten,
  unless you pass ``force``;
* restore never deletes a file that is not in the snapshot;
* a manifest path that escapes the target root is refused (zip-slip guard).

Nothing here deletes anything, and nothing writes outside the target root.
"""

from __future__ import annotations

import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional, Sequence

from .audit import EXCLUDE_DIRS, sha256_file

MANIFEST_NAME = "manifest.json"
DEFAULT_DIR = Path(".molt") / "snapshots"
MAX_FILE_BYTES = 50 * 1024 * 1024


class SnapshotError(RuntimeError):
    """A snapshot could not be written, read or restored."""


@dataclass
class SnapshotEntry:
    path: str
    sha256: str
    size: int
    mtime: float

    def as_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "size": self.size,
            "mtime": self.mtime,
        }


@dataclass
class Snapshot:
    name: str
    label: str
    created: str
    root: str
    entries: list[SnapshotEntry]
    archive: Path

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "label": self.label,
            "created": self.created,
            "root": self.root,
            "archive": str(self.archive),
            "files": len(self.entries),
            "entries": [entry.as_dict() for entry in self.entries],
        }

    @property
    def total_bytes(self) -> int:
        return sum(entry.size for entry in self.entries)


@dataclass
class RestoreItem:
    path: str
    action: str  # unchanged | create | overwrite | blocked | skipped
    detail: str = ""


@dataclass
class RestoreReport:
    snapshot: str
    target_root: str
    dry_run: bool
    items: list[RestoreItem] = field(default_factory=list)

    def count(self, action: str) -> int:
        return sum(1 for item in self.items if item.action == action)

    def as_dict(self) -> dict[str, object]:
        actions = sorted({item.action for item in self.items})
        return {
            "snapshot": self.snapshot,
            "target_root": self.target_root,
            "dry_run": self.dry_run,
            "counts": {action: self.count(action) for action in actions},
            "items": [
                {"path": item.path, "action": item.action, "detail": item.detail}
                for item in self.items
            ],
        }

    def text(self) -> str:
        head = "dry run" if self.dry_run else "applied"
        lines = [
            f"snapshot: {self.snapshot}",
            f"target:   {self.target_root}",
            f"mode:     {head}",
            "",
        ]
        for item in self.items:
            suffix = f"  ({item.detail})" if item.detail else ""
            lines.append(f"  {item.action:<9} {item.path}{suffix}")
        if not self.items:
            lines.append("  (empty snapshot)")
        if self.dry_run:
            lines.append("")
            lines.append("nothing written. add --apply to restore.")
        return "\n".join(lines)


def create_snapshot(
    paths: Sequence[Path | str],
    out_dir: Path | str = DEFAULT_DIR,
    label: str = "",
    root: Path | str = ".",
) -> Snapshot:
    """Write a zip of the given files. Additive: nothing is deleted."""
    root_path = Path(root).resolve()
    out_path = Path(out_dir)
    out_abs = out_path.resolve()

    files: set[Path] = set()
    for raw in paths:
        candidate = Path(raw)
        if not candidate.exists():
            raise SnapshotError(f"no such path: {candidate}")
        if candidate.is_file():
            files.add(candidate.resolve())
            continue
        for child in sorted(candidate.rglob("*")):
            if not child.is_file():
                continue
            if EXCLUDE_DIRS & set(child.parts):
                continue
            resolved = child.resolve()
            if out_abs == resolved or out_abs in resolved.parents:
                continue  # never snapshot the snapshot folder
            files.add(resolved)

    if not files:
        raise SnapshotError("nothing to snapshot")

    entries: list[SnapshotEntry] = []
    for path in sorted(files):
        try:
            relative = path.relative_to(root_path)
        except ValueError as exc:
            raise SnapshotError(f"{path} is outside root {root_path}") from exc
        stat = path.stat()
        if stat.st_size > MAX_FILE_BYTES:
            raise SnapshotError(f"{relative} is larger than {MAX_FILE_BYTES} bytes")
        entries.append(
            SnapshotEntry(
                path=str(relative),
                sha256=sha256_file(path),
                size=stat.st_size,
                mtime=stat.st_mtime,
            )
        )

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", label).strip("-")
    name = f"snap-{stamp}" + (f"-{slug}" if slug else "")
    out_path.mkdir(parents=True, exist_ok=True)
    archive = out_path / f"{name}.zip"
    counter = 1
    while archive.exists():
        counter += 1
        archive = out_path / f"{name}-{counter}.zip"

    manifest = {
        "name": archive.stem,
        "label": label,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "root": str(root_path),
        "files": len(entries),
        "entries": [entry.as_dict() for entry in entries],
    }

    try:
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr(MANIFEST_NAME, json.dumps(manifest, indent=2))
            for entry in entries:
                bundle.write(root_path / entry.path, entry.path)
    except OSError as exc:
        raise SnapshotError(f"cannot write {archive}: {exc}") from exc

    return Snapshot(
        name=str(manifest["name"]),
        label=label,
        created=str(manifest["created"]),
        root=str(root_path),
        entries=entries,
        archive=archive,
    )


def load_snapshot(archive: Path | str) -> Snapshot:
    """Read a snapshot's manifest without extracting anything."""
    path = Path(archive)
    if not path.is_file():
        raise SnapshotError(f"no snapshot at {path}")
    try:
        with zipfile.ZipFile(path) as bundle:
            manifest = json.loads(bundle.read(MANIFEST_NAME).decode("utf-8"))
    except (KeyError, OSError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
        raise SnapshotError(f"cannot read {path}: {exc}") from exc

    raw_entries = manifest.get("entries")
    if not isinstance(raw_entries, list):
        raise SnapshotError(f"{path} has no entry list")

    entries: list[SnapshotEntry] = []
    for row in raw_entries:
        if not isinstance(row, dict) or "path" not in row:
            continue
        entries.append(
            SnapshotEntry(
                path=str(row["path"]),
                sha256=str(row.get("sha256", "")),
                size=int(row.get("size", 0)),
                mtime=float(row.get("mtime", 0.0)),
            )
        )

    return Snapshot(
        name=str(manifest.get("name", path.stem)),
        label=str(manifest.get("label", "")),
        created=str(manifest.get("created", "")),
        root=str(manifest.get("root", "")),
        entries=entries,
        archive=path,
    )


def list_snapshots(out_dir: Path | str = DEFAULT_DIR) -> list[Snapshot]:
    """All readable snapshots in a folder, newest name last."""
    folder = Path(out_dir)
    if not folder.is_dir():
        return []
    found: list[Snapshot] = []
    for archive in sorted(folder.glob("*.zip")):
        try:
            found.append(load_snapshot(archive))
        except SnapshotError:
            continue
    return found


def restore_snapshot(
    snapshot: Snapshot | Path | str,
    target_root: Path | str = ".",
    apply: bool = False,
    force: bool = False,
) -> RestoreReport:
    """Compare a snapshot with a tree, then optionally write it back.

    A file that changed since the snapshot is blocked unless ``force`` is set.
    A file that does not exist is created. A file that matches is left alone.
    """
    snap = snapshot if isinstance(snapshot, Snapshot) else load_snapshot(snapshot)
    if not snap.entries:
        raise SnapshotError(f"{snap.name} has no files to restore")

    root = Path(target_root).resolve()
    report = RestoreReport(snapshot=snap.name, target_root=str(root), dry_run=not apply)

    try:
        bundle = zipfile.ZipFile(snap.archive)
    except (OSError, zipfile.BadZipFile) as exc:
        raise SnapshotError(f"cannot open {snap.archive}: {exc}") from exc

    with bundle:
        for entry in snap.entries:
            target = (root / entry.path).resolve()
            if target != root and root not in target.parents:
                report.items.append(
                    RestoreItem(entry.path, "skipped", "path escapes the target root")
                )
                continue

            current = sha256_file(target) if target.is_file() else None
            if current == entry.sha256:
                report.items.append(RestoreItem(entry.path, "unchanged"))
                continue
            if current is not None and not force:
                report.items.append(
                    RestoreItem(entry.path, "blocked", "changed since snapshot; use --force")
                )
                continue

            action = "create" if current is None else "overwrite"
            if apply:
                try:
                    payload = bundle.read(entry.path)
                except KeyError:
                    report.items.append(
                        RestoreItem(entry.path, "skipped", "missing from the archive")
                    )
                    continue
                if sha256_hex(payload) != entry.sha256:
                    report.items.append(
                        RestoreItem(entry.path, "skipped", "archive content does not match manifest")
                    )
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
            report.items.append(RestoreItem(entry.path, action))

    return report


def sha256_hex(payload: bytes) -> str:
    import hashlib

    return hashlib.sha256(payload).hexdigest()


def resolve_snapshot(name: str, out_dir: Path | str = DEFAULT_DIR) -> Snapshot:
    """Find a snapshot by archive path or by name inside ``out_dir``."""
    candidate = Path(name)
    if candidate.is_file():
        return load_snapshot(candidate)
    folder = Path(out_dir)
    for option in (folder / name, folder / f"{name}.zip"):
        if option.is_file():
            return load_snapshot(option)
    raise SnapshotError(f"no snapshot named {name} in {folder}")
