"""Inventory scanner: grouping, dedupe, syntax status, staging."""

from pathlib import Path

from molt.audit import (
    duplicate_groups,
    group_by_name,
    inventory_markdown,
    scan,
    stage_new,
)


def make_tree(root: Path):
    (root / "a").mkdir(parents=True)
    (root / "b").mkdir(parents=True)
    (root / "a" / "1234567890__molt.py").write_text("print('one')\n", encoding="utf-8")
    (root / "b" / "molt.py").write_text("print('one')\n", encoding="utf-8")
    (root / "b" / "abcdef1234__molt.py").write_text("print('two')\n", encoding="utf-8")
    (root / "a" / "watchdog.sh").write_text("echo hi\n", encoding="utf-8")
    (root / "a" / "notes.txt").write_text("molt\n", encoding="utf-8")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "molt.js").write_text("x\n", encoding="utf-8")
    return root


def test_scan_matches_keywords_and_suffixes(tmp_path):
    root = make_tree(tmp_path)
    records = scan([root])
    names = sorted(record.name for record in records)
    assert names == ["molt.py", "molt.py", "molt.py", "watchdog.sh"]
    assert not any("node_modules" in str(record.path) for record in records)


def test_name_prefix_is_stripped(tmp_path):
    root = make_tree(tmp_path)
    records = scan([root])
    assert all("__" not in record.name for record in records)


def test_grouping_is_newest_first(tmp_path):
    root = make_tree(tmp_path)
    newest = root / "b" / "abcdef1234__molt.py"
    newest.write_text("print('two plus')\n", encoding="utf-8")
    groups = group_by_name(scan([root]))
    assert len(groups["molt.py"]) == 3
    assert groups["molt.py"][0].path == newest


def test_overlapping_roots_do_not_double_count(tmp_path):
    root = make_tree(tmp_path)
    overlapping = scan([root, root / "a"])
    separate = scan([root])
    assert len(overlapping) == len(separate)


def test_duplicate_detection(tmp_path):
    root = make_tree(tmp_path)
    duplicates = duplicate_groups(scan([root]))
    assert len(duplicates) == 1
    assert len(next(iter(duplicates.values()))) == 2


def test_syntax_status_flags_broken_file(tmp_path):
    root = tmp_path
    (root / "molt_broken.py").write_text("def f():\npass\n", encoding="utf-8")
    (root / "molt_ok.py").write_text("def f():\n    pass\n", encoding="utf-8")
    records = {record.name: record for record in scan([root])}
    assert records["molt_ok.py"].syntax == "ok"
    assert records["molt_broken.py"].syntax.startswith("IndentationError")


def test_global_after_use_is_reported(tmp_path):
    """compile() catches what ast.parse() accepts."""
    source = "MODEL = 'a'\n\ndef main():\n    print(MODEL)\n    global MODEL\n    MODEL = 'b'\n"
    (tmp_path / "molt_global.py").write_text(source, encoding="utf-8")
    record = scan([tmp_path])[0]
    assert record.syntax.startswith("SyntaxError")


def test_markdown_lists_broken_files(tmp_path):
    root = make_tree(tmp_path)
    report = inventory_markdown(scan([root]))
    assert "# MoLT inventory" in report
    assert "Unique contents" in report
    assert "Exact duplicates" in report
    assert "`molt.py`" in report


def test_stage_new_is_additive(tmp_path):
    source = make_tree(tmp_path / "src")
    destination = tmp_path / "stage"
    destination.mkdir()
    existing = destination / "keep.txt"
    existing.write_text("do not touch\n", encoding="utf-8")

    copied = stage_new(scan([source]), destination)
    assert copied
    assert existing.read_text(encoding="utf-8") == "do not touch\n"

    second = stage_new(scan([source]), destination)
    assert second == []
