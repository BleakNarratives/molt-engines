"""MoLT greenhouse: a terminal interface for the engine.

Not a chat clone and not a spinner. A task is planted, and each ring grows up
the trunk. Newest ring at the top. The best ring is a seed head. The right
pane explains the ring you have selected.

Keys
----
r       plant a task (type it, Enter to grow, Esc to cancel)
j / k   move the selection down / up
c       scan the tree for crumbs and show the result
?       help
q       quit

Design notes
------------
* ``render_frame`` is a pure function. It takes a state and a size and returns
  plain ASCII lines. That makes the layout testable without a terminal, and it
  keeps curses out of the drawing logic.
* curses is imported only in the curses entry point, so ``--preview`` and the
  tests run on a machine with no terminal at all.
* ASCII only. Box drawing and colour come from the terminal, not from
  Unicode glyphs.
"""

from __future__ import annotations

import argparse
import queue
import sys
import textwrap
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .config import Config
from .crumbs import scan_crumbs
from .engine import Attempt, MoltEngine, RunReport
from .judge import build_judge
from .llm import DryRunLLM, LLMError, build_client
from .memory import ImprovementMemory
from .persona import PersonaError, load_persona

MIN_WIDTH = 56
MIN_HEIGHT = 16
BAR_WIDTH = 10

HINTS = "r run   j/k select   c crumbs   ? help   q quit"
SEED_ART = [
    "        .",
    "       / \\",
    "      / | \\",
    "     /  |  \\",
    "     |  |  |",
]

EngineFactory = Callable[[Callable[[Attempt], None]], MoltEngine]


@dataclass
class TuiState:
    """Everything the frame needs. No curses objects in here."""

    task: str = ""
    rings: list[Attempt] = field(default_factory=list)
    best_score: float = 0.0
    status: str = "idle"  # idle | running | done | error
    message: str = ""
    detail: str = ""
    detail_title: str = "RING"
    selected: int = 0  # 0 is the newest ring
    model: str = ""
    persona: str = ""
    input_buffer: str = ""
    input_mode: bool = False
    help_visible: bool = False

    def newest_first(self) -> list[Attempt]:
        return list(reversed(self.rings))

    def selected_ring(self) -> Optional[Attempt]:
        ordered = self.newest_first()
        if not ordered:
            return None
        index = min(max(0, self.selected), len(ordered) - 1)
        return ordered[index]


# ---------------------------------------------------------------------------
# Pure rendering
# ---------------------------------------------------------------------------


def render_frame(state: TuiState, width: int = 100, height: int = 32) -> list[str]:
    """Build the whole screen as ASCII lines of exactly ``width`` columns."""
    width = max(MIN_WIDTH, min(int(width), 200))
    height = max(MIN_HEIGHT, min(int(height), 60))

    inner = width - 2
    left = max(24, int(inner * 0.46))
    right = inner - left - 1
    pane_rows = height - 6  # top, header, divider, input, hints, bottom

    lines = [_top_border(width, " MoLT greenhouse ")]
    lines.append(_row(_header(state), inner))
    lines.append("+" + "-" * left + "+" + "-" * right + "+")

    left_rows = _left_pane(state, left, pane_rows)
    right_rows = _right_pane(state, right, pane_rows)
    for index in range(pane_rows):
        left_text = left_rows[index] if index < len(left_rows) else ""
        right_text = right_rows[index] if index < len(right_rows) else ""
        lines.append("|" + _fit(left_text, left) + "|" + _fit(right_text, right) + "|")

    lines.append(_row(_input_line(state), inner))
    lines.append(_row(HINTS, inner))
    lines.append("+" + "-" * (width - 2) + "+")
    return lines[:height]


def _top_border(width: int, title: str) -> str:
    head = f"+-- {title.strip()} "
    fill = width - len(head) - 1
    return head + "-" * max(0, fill) + "+"


def _header(state: TuiState) -> str:
    parts = [
        f"best {state.best_score:0.2f}",
        f"rings {len(state.rings)}",
        f"growth {sum(1 for ring in state.rings if ring.is_improvement)}",
    ]
    if state.model:
        parts.append(f"model {state.model}")
    if state.persona:
        parts.append(f"persona {state.persona}")
    seed = state.task.strip() or "(no seed)"
    return " | ".join(parts) + f" | seed: {_shorten(seed, 40)}"


def _left_pane(state: TuiState, width: int, rows: int) -> list[str]:
    title = "RINGS" + ("  (growing...)" if state.status == "running" else "")
    out = [title, ""]

    ordered = state.newest_first()
    if not ordered:
        out.extend(SEED_ART)
        out.append("")
        out.append("No rings yet. Press r, type a task,")
        out.append("then Enter. The tree grows upward.")
        return out

    scores = [ring.score for ring in ordered]
    # On a tie, the newest ring (first in this list) keeps the star.
    best_index = scores.index(max(scores)) if scores else -1
    for position, ring in enumerate(ordered):
        glyph = "*" if position == best_index else (
            "/" if ring.is_improvement else "|"
        )
        marker = ">" if position == state.selected else " "
        filled = max(0, min(BAR_WIDTH, int(round(ring.score * BAR_WIDTH))))
        bar = "#" * filled + "-" * (BAR_WIDTH - filled)
        out.append(
            f"{marker}{glyph} ring {ring.iteration:<2} {ring.score:0.2f} {bar}"
        )
        if len(out) >= rows:
            return out
    return out


def _right_pane(state: TuiState, width: int, rows: int) -> list[str]:
    if state.help_visible:
        body = _help_body(width)
        return ["HELP"] + body + _push_status(state, width)

    if state.detail:
        body = _wrap(state.detail, width - 2)
        return [state.detail_title] + body[: rows - 1]

    ring = state.selected_ring()
    if ring is None:
        return ["RING"] + _wrap(
            "Nothing selected. Plant a task, then pick a ring with j and k.", width - 2
        )
    title = f"RING {ring.iteration}   score {ring.score:0.2f}"
    if ring.is_improvement:
        title += "   growth"
    body: list[str] = [title, "-" * min(width - 2, len(title))]
    body.extend(_wrap(f"why: {ring.reasoning or '(no reasoning)'}", width - 2))
    body.append("")
    body.append("output:")
    body.extend(_wrap(ring.output or "(empty)", width - 2))
    return body[:rows]


def _help_body(width: int) -> list[str]:
    return _wrap(
        "r plants a task. j and k move the selection. c scans for crumbs. "
        "? closes this help. q quits. The bar is the score out of 1.00. "
        "A * is the best ring so far, / is a ring that improved, "
        "| is a ring that did not.",
        width - 2,
    )


def _push_status(state: TuiState, width: int) -> list[str]:
    if not state.message:
        return [""]
    return _wrap(state.message, width - 2)


def _input_line(state: TuiState) -> str:
    if state.input_mode:
        return "> " + state.input_buffer + "_"
    if state.status == "running":
        return "> growing... " + (state.message or "")
    if state.status == "error":
        return "> error: " + (state.message or "unknown failure")
    if state.status == "done":
        return "> done: " + (state.message or "finished")
    return "> " + (state.message or "press r to plant a task")


def _row(text: str, inner: int) -> str:
    return "|" + _fit(text, inner) + "|"


def _fit(text: str, width: int) -> str:
    text = text[:width]
    return text + " " * (width - len(text))


def _wrap(text: str, width: int) -> list[str]:
    if width < 4:
        return [text[: max(0, width)]]
    lines: list[str] = []
    for paragraph in str(text).splitlines() or [""]:
        if not paragraph.strip():
            lines.append("")
            continue
        lines.extend(textwrap.wrap(paragraph, width=width, break_long_words=True))
    return lines


def _shorten(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


# ---------------------------------------------------------------------------
# Curses shell
# ---------------------------------------------------------------------------


class TuiApp:
    """Holds state, runs the engine in a thread, draws frames."""

    def __init__(
        self,
        state: TuiState,
        make_engine: EngineFactory,
        iterations: int = 3,
    ) -> None:
        self.state = state
        self.make_engine = make_engine
        self.iterations = max(1, int(iterations))
        self.events: queue.Queue = queue.Queue()
        self.thread: Optional[threading.Thread] = None

    # -- engine thread ------------------------------------------------------

    def start_run(self) -> None:
        task = (self.state.input_buffer or self.state.task).strip()
        if not task:
            self.state.message = "type a task first"
            return
        if self.thread is not None and self.thread.is_alive():
            return

        self.state.task = task
        self.state.rings = []
        self.state.best_score = 0.0
        self.state.selected = 0
        self.state.detail = ""
        self.state.detail_title = "RING"
        self.state.status = "running"
        self.state.message = "planting seed"
        self.thread = threading.Thread(target=self._work, args=(task,), daemon=True)
        self.thread.start()

    def _work(self, task: str) -> None:
        try:
            engine = self.make_engine(lambda attempt: self.events.put(("ring", attempt)))
            report = engine.run(task)
        except Exception as exc:  # a dead backend must not kill the screen
            self.events.put(("error", str(exc)))
            return
        self.events.put(("done", report))

    def drain(self, limit: int = 64) -> None:
        for _ in range(limit):
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                return
            if kind == "ring":
                self.state.rings.append(payload)
                self.state.best_score = max(
                    self.state.best_score, float(payload.score)
                )
                self.state.selected = 0
                self.state.message = f"ring {payload.iteration} scored {payload.score:0.2f}"
            elif kind == "done":
                report = payload
                self.state.status = "done"
                self.state.message = (
                    f"{len(report.attempts)} rings, best {report.best_score:0.2f}"
                )
                if report.errors:
                    self.state.message += f" ({len(report.errors)} errors)"
            elif kind == "error":
                self.state.status = "error"
                self.state.message = str(payload)

    # -- input --------------------------------------------------------------

    def handle(self, key: Any) -> bool:
        """Return False to quit."""
        if self.state.input_mode:
            return self._handle_input(key)

        if key in ("q", "Q"):
            return False
        if key == "?":
            self.state.help_visible = not self.state.help_visible
            return True
        if key == "r":
            self.state.input_mode = True
            self.state.input_buffer = ""
            self.state.help_visible = False
            return True
        if key in ("j", "J"):
            self._move(1)
            return True
        if key in ("k", "K"):
            self._move(-1)
            return True
        if key == "c":
            self.scan_crumbs()
            return True
        return True

    def _handle_input(self, key: Any) -> bool:
        if key in ("\n", "\r"):
            self.state.input_mode = False
            self.start_run()
            return True
        if key == "\x1b":
            self.state.input_mode = False
            self.state.message = "cancelled"
            return True
        if key in ("\x7f", "\b"):
            self.state.input_buffer = self.state.input_buffer[:-1]
            return True
        if isinstance(key, str) and len(key) == 1 and key.isprintable():
            if len(self.state.input_buffer) < 300:
                self.state.input_buffer += key
        return True

    def _move(self, delta: int) -> None:
        count = len(self.state.rings)
        if count == 0:
            return
        self.state.selected = max(0, min(count - 1, self.state.selected + delta))
        self.state.detail = ""
        self.state.help_visible = False

    def scan_crumbs(self) -> None:
        report = scan_crumbs(["."], days=90)
        self.state.detail_title = "CRUMBS"
        self.state.detail = report.text()
        self.state.help_visible = False

    # -- drawing ------------------------------------------------------------

    def draw(self, stdscr: Any) -> None:
        import curses

        stdscr.erase()
        height, width = stdscr.getmaxyx()
        frame = render_frame(self.state, width=width, height=height)
        for y, line in enumerate(frame):
            attr = curses.color_pair(0)
            stripped = line.strip(" |+")
            if "*" in stripped[:1]:
                attr = curses.color_pair(1) | curses.A_BOLD
            elif "/" in stripped[:1]:
                attr = curses.color_pair(1)
            elif stripped.startswith(">"):
                attr = curses.color_pair(3) | curses.A_BOLD
            elif stripped.startswith("RING") or stripped.startswith("CRUMBS"):
                attr = curses.color_pair(2) | curses.A_BOLD
            elif state_is_error(self.state) and stripped.startswith(">"):
                attr = curses.color_pair(4) | curses.A_BOLD
            try:
                stdscr.addstr(y, 0, line[: width - 1], attr)
            except curses.error:
                pass
        stdscr.refresh()

    def loop(self, stdscr: Any) -> None:
        import curses

        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_GREEN, -1)
        curses.init_pair(2, curses.COLOR_CYAN, -1)
        curses.init_pair(3, curses.COLOR_YELLOW, -1)
        curses.init_pair(4, curses.COLOR_RED, -1)
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        stdscr.timeout(120)

        running = True
        while running:
            self.drain()
            self.draw(stdscr)
            try:
                key = stdscr.get_wch()
            except curses.error:
                continue
            except KeyboardInterrupt:
                break
            running = self.handle(key)


def state_is_error(state: TuiState) -> bool:
    return state.status == "error"


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def make_engine_factory(
    config: Config,
    persona_text: str = "",
    offline: bool = False,
    allow_self_judge: bool = False,
    seed: Optional[int] = None,
) -> EngineFactory:
    """Build a factory that returns a fresh engine for each run."""

    def factory(on_attempt: Callable[[Attempt], None]) -> MoltEngine:
        llm = DryRunLLM() if offline else build_client(
            config.backend,
            host=config.ollama_host,
            model=config.model,
            timeout=config.timeout,
            api_base=config.api_base,
            api_key=config.api_key,
            temperature=config.temperature,
        )
        judge = None if offline else build_judge(config, llm)
        return MoltEngine(
            llm,
            judge=judge,
            memory=ImprovementMemory(config.memory_path),
            iterations=config.iterations,
            persona=persona_text,
            on_attempt=on_attempt,
            run_dir=config.runs_dir,
            allow_self_judge=allow_self_judge,
            seed=seed,
        )

    return factory


def preview(
    width: int = 100,
    height: int = 30,
    iterations: int = 5,
    offline: bool = True,
    persona: str = "",
) -> str:
    """Run the engine to completion and print one frame. No terminal needed."""
    state = TuiState(task="preview of the greenhouse", model="dry-run", persona=persona)
    engine = MoltEngine(
        DryRunLLM(),
        iterations=iterations,
        persona=persona,
        on_attempt=lambda attempt: state.rings.append(attempt),
    )
    report = engine.run(state.task)
    state.best_score = report.best_score
    state.status = "done"
    state.message = f"{len(report.attempts)} rings, best {report.best_score:0.2f}"
    if state.rings:
        state.selected = 0
    return "\n".join(render_frame(state, width=width, height=height))


def run(
    offline: bool = False,
    iterations: Optional[int] = None,
    persona: Optional[str] = None,
    judge_model: Optional[str] = None,
    allow_self_judge: bool = False,
    seed: Optional[int] = None,
) -> int:
    """Start the curses interface."""
    import curses

    config = Config.from_env(
        persona=persona,
        iterations=iterations,
        judge_model=judge_model,
        seed=seed,
    )

    persona_text = ""
    if config.persona:
        try:
            persona_text = load_persona(config.persona)
        except PersonaError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    if not offline:
        try:
            llm = build_client(
                config.backend,
                host=config.ollama_host,
                model=config.model,
                timeout=config.timeout,
                api_base=config.api_base,
                api_key=config.api_key,
                temperature=config.temperature,
            )
            judge = build_judge(config, llm)
            MoltEngine(llm, judge=judge, iterations=1,
                       allow_self_judge=allow_self_judge, seed=seed)
        except (LLMError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    state = TuiState(model="dry-run" if offline else config.model,
                     persona=config.persona)
    app = TuiApp(
        state,
        make_engine_factory(
            config, persona_text, offline,
            allow_self_judge=allow_self_judge, seed=seed,
        ),
        iterations=config.iterations,
    )
    try:
        curses.wrapper(app.loop)
    except KeyboardInterrupt:
        return 0
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="molt-tui", description="MoLT greenhouse - a terminal view of the engine"
    )
    parser.add_argument("--offline", action="store_true",
                        help="use the dry-run backend, no model call")
    parser.add_argument("--iters", type=int, default=None, help="rings per run")
    parser.add_argument("--persona", default=None, help="persona name or path")
    parser.add_argument("--preview", action="store_true",
                        help="print one frame and exit, no terminal needed")
    parser.add_argument("--width", type=int, default=100, help="preview width")
    parser.add_argument("--height", type=int, default=30, help="preview height")
    parser.add_argument("--judge-model", default=None,
                        help="separate model for scoring")
    parser.add_argument("--allow-self-judge", action="store_true",
                        help="let the writer model judge itself")
    parser.add_argument("--seed", type=int, default=None, help="base seed")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    if args.preview:
        print(preview(
            width=args.width,
            height=args.height,
            iterations=args.iters or 5,
            persona=args.persona or "",
        ))
        return 0

    return run(
        offline=args.offline,
        iterations=args.iters,
        persona=args.persona,
        judge_model=args.judge_model,
        allow_self_judge=args.allow_self_judge,
        seed=args.seed,
    )


if __name__ == "__main__":
    raise SystemExit(main())
