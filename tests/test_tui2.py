"""Workbench layout: tabs, splash, palette, lists, ASCII discipline."""

from molt.crumbs import Crumb, CrumbReport
from molt.engine import Attempt
from molt.snapshot import Snapshot
from molt.tui2 import (
    BUTTSCORP,
    MIN_HEIGHT,
    MIN_WIDTH,
    SLOGANS,
    TABS,
    WorkState,
    load_forks,
    load_snapshots,
    render_workbench,
    slogan,
)


def ring(iteration, score):
    return Attempt(iteration=iteration, output="out", score=score,
                   reasoning="why", is_improvement=True)


def state(**kwargs):
    base = WorkState(splash=False)
    for key, value in kwargs.items():
        setattr(base, key, value)
    return base


def test_frame_is_exact_size_and_ascii():
    frame = render_workbench(WorkState(), width=92, height=26)
    assert len(frame) == 26
    assert {len(line) for line in frame} == {92}
    assert all(line.isascii() for line in frame)


def test_clamps_to_the_minimum():
    frame = render_workbench(WorkState(), width=20, height=4)
    assert len(frame) == MIN_HEIGHT
    assert {len(line) for line in frame} == {MIN_WIDTH}


def test_header_carries_the_buttscorp_mark_and_tab():
    text = "\n".join(render_workbench(state(tab=1), width=110, height=28))
    assert "BUTTSCORP" in text
    assert "CRUMBS" in text


def test_tab_bar_marks_the_active_tab():
    line = next(
        entry for entry in render_workbench(state(tab=2), width=110, height=28)
        if "[3 FORKS]" in entry
    )
    assert " 4 SNAPSHOTS " in line


def test_every_tab_renders_its_own_empty_state():
    for tab in range(len(TABS)):
        text = "\n".join(render_workbench(state(tab=tab), width=100, height=28))
        assert TABS[tab] in text


def test_rings_tab_lists_growth():
    seed = state()
    seed.rings = [ring(1, 0.3), ring(2, 0.8)]
    seed.best_score = 0.8
    text = "\n".join(render_workbench(seed, width=110, height=32))
    assert "ring 2" in text
    assert "0.80" in text
    assert "* ring 2" in text


def test_crumbs_tab_lists_findings():
    report = CrumbReport(crumbs=[
        Crumb("broken_syntax", "a.py", "IndentationError", 12),
        Crumb("marker", "b.py", "TODO: fix", 4),
    ])
    text = "\n".join(render_workbench(state(tab=1, crumb_report=report), width=120, height=32))
    assert "broken_syntax" in text
    assert "a.py:12" in text
    assert "proposals" in text


def test_forks_tab_lists_scores():
    forks = [
        {"name": "Red Team", "type": "Objection", "score": 9, "concept": "attack it"},
        {"name": "Mentor", "type": "Audience", "score": 7, "concept": "teach it"},
    ]
    text = "\n".join(render_workbench(state(tab=2, forks=forks), width=110, height=30))
    assert "9.0" in text
    assert "Red Team" in text


def test_snapshots_tab_lists_snapshots():
    snaps = [{"name": "snap-1", "files": 12, "created": "2026-12-09T15:00:00+00:00",
              "label": "before"}]
    text = "\n".join(render_workbench(state(tab=3, snapshots=snaps), width=120, height=30))
    assert "snap-1" in text
    assert "12 files" in text


def test_selection_marker_moves():
    seed = state()
    seed.rings = [ring(1, 0.2), ring(2, 0.9)]
    seed.selected = 1
    frame = render_workbench(seed, width=100, height=30)
    rows = [line for line in frame if "ring 1" in line]
    assert rows and rows[0].lstrip("|").startswith(">")


def test_splash_shows_the_banner_and_a_slogan():
    text = "\n".join(render_workbench(WorkState(splash=True), width=100, height=30))
    assert BUTTSCORP[0][:14] in text
    assert any(item in text for item in SLOGANS)
    assert "[ any key ]" in text
    assert slogan() in SLOGANS


def test_banner_is_five_ascii_rows_that_fit_a_narrow_screen():
    assert len(BUTTSCORP) == 5
    assert all(row.isascii() for row in BUTTSCORP)
    assert max(len(row) for row in BUTTSCORP) <= 56
    # C and O must differ, or the word reads as BUTTBOAR.
    # Cells are 5 wide, 6 apart: B U T T S C O R P start at 0,6,12,...,48.
    assert BUTTSCORP[0][30:35] == " ####"  # C: open on the right
    assert BUTTSCORP[0][36:41] == " ### "  # O: closed on both sides


def test_splash_falls_back_to_a_word_on_a_narrow_screen():
    text = "\n".join(render_workbench(WorkState(splash=True), width=60, height=20))
    assert "BUTTSCORP" in text
    assert "any key" in text


def test_palette_and_task_input_lines():
    text = "\n".join(render_workbench(state(input_kind="command", input_buffer="run x"),
                                     width=100, height=28))
    assert ": run x_" in text
    text = "\n".join(render_workbench(state(input_kind="task", input_buffer="explain"),
                                     width=100, height=28))
    assert "> explain_" in text


def test_help_replaces_the_body():
    text = "\n".join(render_workbench(state(help_visible=True), width=110, height=30))
    assert "! shows the ButtsCorp splash" in text


def test_load_forks_reads_and_sorts(tmp_path):
    path = tmp_path / "forks.json"
    path.write_text(
        '{"forks": [{"name": "low", "score": 3}, {"name": "high", "score": 9}]}',
        encoding="utf-8",
    )
    forks, note = load_forks(path)
    assert [fork["name"] for fork in forks] == ["high", "low"]
    assert "loaded 2 forks" in note


def test_load_forks_missing_file_is_quiet(tmp_path):
    forks, note = load_forks(tmp_path / "nope.json")
    assert forks == []
    assert note == ""


def test_load_snapshots_reads_the_folder(tmp_path, monkeypatch):
    calls = []

    def fake_list(out_dir):
        calls.append(out_dir)
        return [Snapshot("snap-a", "label", "2026-12-09", "/r", [], tmp_path / "a.zip")]

    monkeypatch.setattr("molt.tui2.list_snapshots", fake_list)
    rows = load_snapshots(tmp_path)
    assert rows[0]["name"] == "snap-a"
    assert rows[0]["files"] == 0
    assert calls == [tmp_path]
