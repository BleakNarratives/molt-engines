"""Crumb catcher: stale files, markers, device paths, duplicates, bad syntax."""

import json
import os
import time

from molt.crumbs import scan_crumbs, write_events


def age(path, days):
    stamp = time.time() - days * 86400
    os.utime(path, (stamp, stamp))


def test_finds_a_stale_file(tmp_path):
    old = tmp_path / "old_notes.py"
    old.write_text("x = 1\n", encoding="utf-8")
    age(old, 400)

    report = scan_crumbs([tmp_path], days=90)
    kinds = [crumb.kind for crumb in report.crumbs]
    assert "stale_file" in kinds
    assert any("old_notes.py" in crumb.path for crumb in report.crumbs)


def test_fresh_file_is_not_stale(tmp_path):
    (tmp_path / "fresh.py").write_text("x = 1\n", encoding="utf-8")
    report = scan_crumbs([tmp_path], days=90)
    assert "stale_file" not in report.counts


def test_marker_is_reported_with_a_line_number(tmp_path):
    path = tmp_path / "work.py"
    path.write_text("x = 1\n# TODO: wire the bus\ny = 2\n", encoding="utf-8")

    report = scan_crumbs([tmp_path])
    markers = [crumb for crumb in report.crumbs if crumb.kind == "marker"]
    assert len(markers) == 1
    assert markers[0].line == 2
    assert "wire the bus" in markers[0].detail


def test_all_four_markers_are_caught(tmp_path):
    path = tmp_path / "notes.py"
    path.write_text("# TODO a\n# FIXME b\n# XXX c\n# HACK d\n", encoding="utf-8")
    report = scan_crumbs([tmp_path])
    assert report.counts["marker"] == 4


def test_word_todo_in_prose_is_not_a_marker(tmp_path):
    path = tmp_path / "crumbs.py"
    path.write_text('"""Finds TODO / FIXME markers."""\nX = ("TODO", "FIXME")\n', encoding="utf-8")
    report = scan_crumbs([tmp_path])
    assert "marker" not in report.counts


def test_device_path_in_markdown_is_documentation(tmp_path):
    (tmp_path / "README.md").write_text("install to /storage/emulated/0/app\n", encoding="utf-8")
    report = scan_crumbs([tmp_path])
    assert "device_path" not in report.counts


def test_device_path_is_flagged(tmp_path):
    path = tmp_path / "old.py"
    path.write_text('LOG = "/storage/emulated/0/RootBase/log"\n', encoding="utf-8")
    report = scan_crumbs([tmp_path])
    assert report.counts["device_path"] == 1
    assert "another device" in report.crumbs[0].detail


def test_duplicate_content_is_flagged(tmp_path):
    (tmp_path / "a.py").write_text("print('same')\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("print('same')\n", encoding="utf-8")
    report = scan_crumbs([tmp_path])
    assert report.counts["duplicate"] == 2


def test_broken_python_is_flagged(tmp_path):
    (tmp_path / "bad.py").write_text("def f():\npass\n", encoding="utf-8")
    report = scan_crumbs([tmp_path])
    broken = [crumb for crumb in report.crumbs if crumb.kind == "broken_syntax"]
    assert len(broken) == 1
    assert broken[0].line > 0
    assert "IndentationError" in broken[0].detail


def test_global_after_use_is_flagged_as_bad_syntax(tmp_path):
    source = "M = 1\n\ndef f():\n    print(M)\n    global M\n    M = 2\n"
    (tmp_path / "glob.py").write_text(source, encoding="utf-8")
    report = scan_crumbs([tmp_path])
    assert report.counts.get("broken_syntax") == 1


def test_clean_tree_reports_clean(tmp_path):
    (tmp_path / "ok.py").write_text("print('fine')\n", encoding="utf-8")
    report = scan_crumbs([tmp_path])
    assert report.clean is True
    assert "clean sweep" in report.text()


def test_excluded_directories_are_skipped(tmp_path):
    inner = tmp_path / "__pycache__"
    inner.mkdir()
    (inner / "todo.py").write_text("# TODO hidden\n", encoding="utf-8")
    report = scan_crumbs([tmp_path])
    assert report.scanned == 0
    assert report.crumbs == []


def test_root_is_not_double_counted(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "x.py").write_text("print(1)\n", encoding="utf-8")
    one = scan_crumbs([tmp_path])
    two = scan_crumbs([tmp_path, tmp_path / "sub"])
    assert one.scanned == two.scanned


def test_report_text_is_pure_ascii(tmp_path):
    (tmp_path / "x.py").write_text("# TODO fix\n", encoding="utf-8")
    text = scan_crumbs([tmp_path]).text()
    assert text.isascii()
    assert "crumb catcher" in text


def test_events_are_json_lines(tmp_path):
    (tmp_path / "x.py").write_text("# TODO fix\n", encoding="utf-8")
    report = scan_crumbs([tmp_path])
    target = tmp_path / "events" / "crumbs.jsonl"

    written = write_events(report, target)
    rows = [json.loads(line) for line in target.read_text().splitlines()]

    assert written == len(rows) == len(report.crumbs) + 1
    assert rows[0]["type"] == "molt.crumb"
    assert rows[0]["kind"] == "marker"
    assert rows[-1]["type"] == "molt.crumb_summary"
    assert rows[-1]["counts"]["marker"] == 1
    assert "ts" in rows[-1]


def test_summary_reports_scanned_and_days(tmp_path):
    (tmp_path / "a.py").write_text("print(1)\n", encoding="utf-8")
    data = scan_crumbs([tmp_path], days=30).as_dict()
    assert data["scanned"] == 1
    assert data["days"] == 30
    assert data["counts"] == {}
    assert data["crumbs"] == []
