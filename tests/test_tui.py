"""Greenhouse layout: exact size, ASCII only, ring states, input line."""

from molt.engine import Attempt, MoltEngine
from molt.llm import DryRunLLM
from molt.tui import (
    MIN_HEIGHT,
    MIN_WIDTH,
    TuiState,
    preview,
    render_frame,
)


def make_ring(iteration, score, improvement=True, reasoning="because", output="text"):
    return Attempt(
        iteration=iteration,
        output=output,
        score=score,
        reasoning=reasoning,
        is_improvement=improvement,
    )


def test_frame_has_exact_size():
    frame = render_frame(TuiState(), width=90, height=28)
    assert len(frame) == 28
    assert {len(line) for line in frame} == {90}


def test_frame_is_pure_ascii():
    state = TuiState(task="explain entropy", model="m", persona="esoteric_helper")
    state.rings = [make_ring(1, 0.4), make_ring(2, 0.75)]
    frame = render_frame(state, width=100, height=30)
    assert all(line.isascii() for line in frame)


def test_clamps_to_minimum_size():
    frame = render_frame(TuiState(), width=10, height=2)
    assert len(frame) == MIN_HEIGHT
    assert all(len(line) == MIN_WIDTH for line in frame)


def test_empty_state_shows_the_seed_and_an_invitation():
    text = "\n".join(render_frame(TuiState(), width=96, height=30))
    assert "No rings yet" in text
    assert "The tree grows upward" in text
    assert "press r to plant a task" in text


def test_header_reports_best_rings_and_growth():
    state = TuiState(task="walk the parser")
    state.rings = [
        make_ring(1, 0.3, improvement=False),
        make_ring(2, 0.82, improvement=True),
    ]
    state.best_score = 0.82
    text = "\n".join(render_frame(state, width=110, height=30))
    assert "best 0.82" in text
    assert "rings 2" in text
    assert "growth 1" in text
    assert "seed: walk the parser" in text


def test_ring_glyphs_show_growth():
    state = TuiState()
    state.rings = [
        make_ring(1, 0.20, improvement=False),
        make_ring(2, 0.55, improvement=True),
        make_ring(3, 0.91, improvement=True),
    ]
    state.best_score = 0.91
    text = "\n".join(render_frame(state, width=110, height=30))
    assert "* ring 3" in text
    assert "/ ring 2" in text
    assert "| ring 1" in text


def test_tied_scores_mark_only_the_newest_ring():
    state = TuiState()
    state.rings = [make_ring(1, 0.5), make_ring(2, 0.5), make_ring(3, 0.5)]
    text = "\n".join(render_frame(state, width=110, height=30))
    assert text.count("* ring") == 1
    assert "* ring 3" in text


def test_top_border_carries_the_title_at_the_left():
    frame = render_frame(TuiState(), width=80, height=20)
    assert frame[0].startswith("+-- MoLT greenhouse ")


def test_newest_ring_is_first_and_selected():
    state = TuiState()
    state.rings = [make_ring(1, 0.2), make_ring(2, 0.9)]
    frame = render_frame(state, width=100, height=30)
    first_ring_row = next(line for line in frame if "ring 2" in line)
    second_ring_row = next(line for line in frame if "ring 1" in line)
    assert frame.index(first_ring_row) < frame.index(second_ring_row)
    assert first_ring_row.lstrip("|").startswith(">")


def test_selected_ring_detail_goes_to_the_right_pane():
    state = TuiState()
    state.rings = [make_ring(1, 0.9, output="a much better answer", reasoning="clearer")]
    state.best_score = 0.9
    text = "\n".join(render_frame(state, width=120, height=32))
    assert "RING 1" in text
    assert "why: clearer" in text
    assert "a much better answer" in text


def test_long_text_is_clipped_not_wrapped_past_the_border():
    state = TuiState(task="x" * 400)
    state.rings = [make_ring(1, 0.5, output="y" * 2000, reasoning="z" * 500)]
    frame = render_frame(state, width=80, height=24)
    assert {len(line) for line in frame} == {80}
    assert all(line.startswith(("+", "|")) for line in frame)


def test_input_mode_shows_the_buffer():
    state = TuiState(input_mode=True, input_buffer="explain gravity")
    text = "\n".join(render_frame(state, width=100, height=30))
    assert "> explain gravity_" in text


def test_running_state_shows_progress():
    state = TuiState(status="running", message="ring 2")
    text = "\n".join(render_frame(state, width=100, height=30))
    assert "growing..." in text
    assert "(growing...)" in text


def test_error_state_is_reported_in_the_input_line():
    state = TuiState(status="error", message="backend down")
    text = "\n".join(render_frame(state, width=100, height=30))
    assert "error: backend down" in text


def test_crumbs_detail_takes_over_the_right_pane():
    state = TuiState(detail_title="CRUMBS", detail="marker (1)\n  a.py:3  TODO: fix")
    text = "\n".join(render_frame(state, width=110, height=30))
    assert "CRUMBS" in text
    assert "TODO: fix" in text


def test_help_overlay_explains_keys():
    state = TuiState(help_visible=True)
    text = "\n".join(render_frame(state, width=110, height=30))
    assert "HELP" in text
    assert "q quits" in text


def test_engine_attempts_fill_the_frame():
    state = TuiState(task="preview")

    def collect(attempt):
        state.rings.append(attempt)

    report = MoltEngine(
        DryRunLLM(), iterations=3, on_attempt=collect
    ).run("preview")
    state.best_score = report.best_score
    frame = render_frame(state, width=100, height=30)

    assert len(state.rings) == 3
    assert sum(1 for line in frame if "ring " in line and "score" not in line) >= 3


def test_preview_renders_without_a_terminal():
    text = preview(width=96, height=26, iterations=3)
    assert "MoLT greenhouse" in text
    assert "RING" in text
    assert "done:" in text
    assert text.isascii()
