"""Crumb catcher: stale files, markers, device paths, duplicates, bad syntax."""

import json
import os
import sys
import time

from molt.crumbs import (
    load_touches,
    proposal_task,
    run_raters,
    scan_crumbs,
    write_events,
)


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

    expected = len(report.crumbs) + len(report.proposals()) + 1
    assert written == len(rows) == expected
    assert rows[0]["type"] == "molt.crumb"
    assert rows[0]["kind"] == "marker"
    assert rows[-1]["type"] == "molt.crumb_summary"
    assert rows[-1]["counts"]["marker"] == 1
    assert "ts" in rows[-1]


def test_events_include_proposals_before_the_summary(tmp_path):
    (tmp_path / "x.py").write_text("# TODO fix\n", encoding="utf-8")
    report = scan_crumbs([tmp_path])
    types = [event["type"] for event in report.events()]
    assert "molt.proposal" in types
    assert types[-1] == "molt.crumb_summary"


def test_proposals_are_unique_and_most_urgent_first(tmp_path):
    (tmp_path / "bad.py").write_text("def f():\npass\n", encoding="utf-8")
    (tmp_path / "notes.py").write_text("# TODO one\n# TODO two\n", encoding="utf-8")
    report = scan_crumbs([tmp_path])
    proposals = report.proposals()
    paths = [item["path"] for item in proposals]
    assert len(paths) == len(set(paths))
    assert proposals[0]["kind"] == "broken_syntax"
    assert proposals[0]["action"] == "repair"


def test_proposals_respect_the_limit(tmp_path):
    for index in range(4):
        (tmp_path / f"bad{index}.py").write_text("def f():\npass\n", encoding="utf-8")
    report = scan_crumbs([tmp_path])
    assert len(report.proposals(limit=2)) == 2
    assert report.proposals(limit=0) == []


def test_load_touches_reads_iso_and_epoch(tmp_path):
    log = tmp_path / "touches.jsonl"
    log.write_text(
        '{"path": "a.py", "ts": "2026-01-01T00:00:00Z"}\n'
        '{"file": "b.py", "ts": 1767225600}\n'
        "not json\n"
        '{"path": "c.py"}\n',
        encoding="utf-8",
    )
    touches = load_touches(log)
    assert touches["a.py"] > 0
    assert touches["b.py"] == 1767225600.0
    assert "c.py" not in touches


def test_overlooked_uses_attention_not_age(tmp_path):
    (tmp_path / "used.py").write_text("print(1)\n", encoding="utf-8")
    (tmp_path / "ignored.py").write_text("print(2)\n", encoding="utf-8")
    base = 2_000_000_000.0
    touches = {"used.py": base, "ignored.py": base - 300 * 86400}

    report = scan_crumbs(
        [tmp_path], days=90, touches=touches, abandoned_days=180, now=base
    )
    overlooked = [crumb.path for crumb in report.crumbs if crumb.kind == "overlooked"]
    assert any("ignored.py" in path for path in overlooked)
    assert not any("used.py" in path for path in overlooked)
    assert report.attention_days == 180


def test_no_touch_log_means_no_overlooked_crumbs(tmp_path):
    (tmp_path / "x.py").write_text("print(1)\n", encoding="utf-8")
    report = scan_crumbs([tmp_path])
    assert "overlooked" not in report.counts
    assert report.attention_days == 0


def test_rater_findings_are_folded_in(tmp_path):
    script = tmp_path / "rater.py"
    script.write_text(
        "import json\n"
        'print(json.dumps({"path": "x.py", "detail": "Dangle 3/10"}))\n',
        encoding="utf-8",
    )
    crumbs, notes = run_raters([f"dangle={sys.executable} {script}"])

    assert [crumb.kind for crumb in crumbs] == ["rater:dangle"]
    assert crumbs[0].detail == "Dangle 3/10"
    assert notes == []


def test_failing_rater_becomes_a_note(tmp_path):
    script = tmp_path / "broken.py"
    script.write_text("import sys\nprint('boom', file=sys.stderr)\nsys.exit(2)\n", encoding="utf-8")
    crumbs, notes = run_raters([f"mini={sys.executable} {script}"])

    assert crumbs == []
    assert notes and "exit 2" in notes[0]


def test_bad_rater_spec_is_a_note():
    crumbs, notes = run_raters(["no equals sign"])
    assert crumbs == []
    assert "want name=command" in notes[0]


def test_proposal_task_reads_the_file(tmp_path):
    path = tmp_path / "bad.py"
    path.write_text("def f():\npass\n", encoding="utf-8")
    result = proposal_task(scan_crumbs([tmp_path]))

    assert result is not None
    name, task = result
    assert name.endswith("bad.py")
    assert "crumb catcher flagged" in task
    assert "def f()" in task


def test_proposal_task_is_none_when_clean(tmp_path):
    (tmp_path / "ok.py").write_text("print(1)\n", encoding="utf-8")
    assert proposal_task(scan_crumbs([tmp_path])) is None


def test_summary_reports_scanned_and_days(tmp_path):
    (tmp_path / "a.py").write_text("print(1)\n", encoding="utf-8")
    data = scan_crumbs([tmp_path], days=30).as_dict()
    assert data["scanned"] == 1
    assert data["days"] == 30
    assert data["counts"] == {}
    assert data["crumbs"] == []
