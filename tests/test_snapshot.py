"""Snapshots: create, list, dry-run restore, forced restore, safety guards."""

import json
import zipfile

import pytest

from molt.snapshot import (
    MANIFEST_NAME,
    SnapshotError,
    create_snapshot,
    list_snapshots,
    load_snapshot,
    resolve_snapshot,
    restore_snapshot,
)


def make_tree(root):
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "a.py").write_text("print('v1')\n", encoding="utf-8")
    (root / "notes.md").write_text("# notes\n", encoding="utf-8")
    (root / "__pycache__").mkdir()
    (root / "__pycache__" / "skip.pyc").write_bytes(b"junk")
    return root


def test_create_writes_a_manifest_and_the_files(tmp_path):
    tree = make_tree(tmp_path / "tree")
    snap = create_snapshot([tree], out_dir=tmp_path / "snaps", label="pre-change", root=tree)

    assert snap.archive.is_file()
    assert len(snap.entries) == 2
    with zipfile.ZipFile(snap.archive) as bundle:
        names = set(bundle.namelist())
        assert MANIFEST_NAME in names
        assert "pkg/a.py" in names
        assert not any("__pycache__" in name for name in names)
        manifest = json.loads(bundle.read(MANIFEST_NAME))
        assert manifest["label"] == "pre-change"
        assert manifest["files"] == 2


def test_create_refuses_an_empty_set(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(SnapshotError):
        create_snapshot([empty], out_dir=tmp_path / "snaps", root=empty)


def test_list_and_resolve(tmp_path):
    tree = make_tree(tmp_path / "tree")
    snap = create_snapshot([tree], out_dir=tmp_path / "snaps", root=tree)

    listed = list_snapshots(tmp_path / "snaps")
    assert [item.name for item in listed] == [snap.name]
    assert resolve_snapshot(snap.name, tmp_path / "snaps").name == snap.name


def test_dry_run_reports_without_writing(tmp_path):
    tree = make_tree(tmp_path / "tree")
    snap = create_snapshot([tree], out_dir=tmp_path / "snaps", root=tree)

    (tree / "pkg" / "a.py").write_text("print('v2')\n", encoding="utf-8")
    (tree / "notes.md").unlink()

    report = restore_snapshot(snap, target_root=tree)
    assert report.dry_run is True
    # Without --force, this is what an apply would do: leave the changed file.
    assert report.count("blocked") == 1
    assert report.count("create") == 1
    assert (tree / "pkg" / "a.py").read_text() == "print('v2')\n"
    assert not (tree / "notes.md").exists()
    assert "nothing written" in report.text()


def test_dry_run_with_force_previews_the_overwrite(tmp_path):
    tree = make_tree(tmp_path / "tree")
    snap = create_snapshot([tree], out_dir=tmp_path / "snaps", root=tree)
    (tree / "pkg" / "a.py").write_text("print('v2')\n", encoding="utf-8")

    report = restore_snapshot(snap, target_root=tree, force=True)
    assert report.count("overwrite") == 1
    assert (tree / "pkg" / "a.py").read_text() == "print('v2')\n"


def test_apply_restores_the_old_content(tmp_path):
    tree = make_tree(tmp_path / "tree")
    snap = create_snapshot([tree], out_dir=tmp_path / "snaps", root=tree)

    (tree / "pkg" / "a.py").write_text("print('v2')\n", encoding="utf-8")
    (tree / "notes.md").unlink()

    report = restore_snapshot(snap, target_root=tree, apply=True, force=True)
    assert report.count("overwrite") == 1
    assert (tree / "pkg" / "a.py").read_text() == "print('v1')\n"
    assert (tree / "notes.md").read_text() == "# notes\n"


def test_changed_file_is_blocked_without_force(tmp_path):
    tree = make_tree(tmp_path / "tree")
    snap = create_snapshot([tree], out_dir=tmp_path / "snaps", root=tree)
    (tree / "pkg" / "a.py").write_text("print('v2')\n", encoding="utf-8")

    report = restore_snapshot(snap, target_root=tree, apply=True)
    assert report.count("blocked") == 1
    assert (tree / "pkg" / "a.py").read_text() == "print('v2')\n"


def test_restore_does_not_delete_extra_files(tmp_path):
    tree = make_tree(tmp_path / "tree")
    snap = create_snapshot([tree], out_dir=tmp_path / "snaps", root=tree)
    extra = tree / "added-later.txt"
    extra.write_text("keep me\n", encoding="utf-8")

    restore_snapshot(snap, target_root=tree, apply=True, force=True)
    assert extra.read_text() == "keep me\n"


def test_manifest_path_escape_is_skipped(tmp_path):
    tree = make_tree(tmp_path / "tree")
    snap = create_snapshot([tree], out_dir=tmp_path / "snaps", root=tree)

    payload = b"evil\n"
    manifest = {
        "name": "evil",
        "label": "",
        "created": "2026-01-01T00:00:00+00:00",
        "root": str(tree),
        "files": 1,
        "entries": [
            {
                "path": "../../escaped.txt",
                "sha256": __import__("hashlib").sha256(payload).hexdigest(),
                "size": len(payload),
                "mtime": 0,
            }
        ],
    }
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as bundle:
        bundle.writestr(MANIFEST_NAME, json.dumps(manifest))
        bundle.writestr("../../escaped.txt", payload)

    report = restore_snapshot(evil, target_root=tree, apply=True, force=True)
    assert report.count("skipped") == 1
    assert not (tmp_path / "escaped.txt").exists()


def test_tampered_archive_content_is_skipped(tmp_path):
    tree = make_tree(tmp_path / "tree")
    snap = create_snapshot([tree], out_dir=tmp_path / "snaps", root=tree)

    rebuilt = tmp_path / "tampered.zip"
    with zipfile.ZipFile(snap.archive) as source, zipfile.ZipFile(rebuilt, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            if name == "pkg/a.py":
                data = b"different\n"
            target.writestr(name, data)

    (tree / "pkg" / "a.py").unlink()
    report = restore_snapshot(rebuilt, target_root=tree, apply=True, force=True)
    assert report.count("skipped") == 1
    assert not (tree / "pkg" / "a.py").exists()


def test_load_rejects_a_non_zip(tmp_path):
    broken = tmp_path / "broken.zip"
    broken.write_text("not a zip", encoding="utf-8")
    with pytest.raises(SnapshotError):
        load_snapshot(broken)


def test_snapshot_out_dir_is_not_snapshotted(tmp_path):
    tree = make_tree(tmp_path / "tree")
    out = tree / ".molt" / "snapshots"
    first = create_snapshot([tree], out_dir=out, root=tree)
    second = create_snapshot([tree], out_dir=out, root=tree)
    assert len(second.entries) == len(first.entries)
    assert not any(".molt" in entry.path for entry in second.entries)
