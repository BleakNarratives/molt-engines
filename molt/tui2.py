"""MoLT workbench: second-generation terminal screen.

Different shape from the greenhouse. This one is a workbench with tabs over the
whole engine, a command line, and a ButtsCorp easter egg.

Tabs
----
1 RINGS      the improvement run, newest ring first
2 CRUMBS     the staleness report, refreshed with c
3 FORKS      the last fork report from forks/forks.json
4 SNAPSHOTS  the snapshots in .molt/snapshots

Keys
----
1-4, Tab   switch tab
j k        move the selection
r          plant a task
c          scan for crumbs
s          take a snapshot
f          load forks/forks.json
!          ButtsCorp splash (the easter egg)
:          command line: run TEXT, crumbs, snap LABEL, fork, tab N, help, quit
?          help
q          quit

`render_workbench` is pure and ASCII-only, so the layout is tested without a
terminal. curses is imported only in the entry point.
"""

from __future__ import annotations

import argparse
import json
import queue
import sys
import textwrap
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .config import Config
from .crumbs import CrumbReport, scan_crumbs
from .engine import Attempt, MoltEngine
from .judge import build_judge
from .llm import DryRunLLM, LLMError, build_client
from .memory import ImprovementMemory
from .persona import PersonaError, load_persona
from .snapshot import SnapshotError, create_snapshot, list_snapshots

MIN_WIDTH = 56
MIN_HEIGHT = 16
BAR_WIDTH = 10
FORKS_FILE = Path("forks") / "forks.json"
SNAPSHOT_DIR = Path(".molt") / "snapshots"

TABS = ("RINGS", "CRUMBS", "FORKS", "SNAPSHOTS")

# 5-row block font. Every glyph is 5 by 5, so the word cannot drift.
_GLYPHS = {
    "B": ("#### ", "#   #", "#### ", "#   #", "#### "),
    "U": ("#   #", "#   #", "#   #", "#   #", " ### "),
    "T": ("#####", "  #  ", "  #  ", "  #  ", "  #  "),
    "S": (" ####", "#    ", " ####", "    #", "#### "),
    "C": (" ####", "#    ", "#    ", "#    ", " ####"),
    "O": (" ### ", "#   #", "#   #", "#   #", " ### "),
    "R": ("#### ", "#   #", "#### ", "#  # ", "#   #"),
    "P": ("#### ", "#   #", "#### ", "#    ", "#    "),
}


def block_text(word: str, gap: int = 1) -> tuple[str, ...]:
    """Render a word in the 5-row font. Unknown letters become blanks."""
    blank = ("     ",) * 5
    return tuple(
        (" " * gap).join(_GLYPHS.get(ch.upper(), blank)[row] for ch in word)
        for row in range(5)
    )


BUTTSCORP = block_text("BUTTSCORP")

SLOGANS = (
    "start at the bottom. grow up.",
    "we smell what you are shipping.",
    "low code. high ground.",
    "built on a tablet, in the rain.",
)

HINTS = "1-4 tab  r run  c crumbs  s snapshot  ! splash  : command  q quit"


# ---------------------------------------------------------------------------
# Small text helpers (the frame is built from these, never from curses)
# ---------------------------------------------------------------------------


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


def _top(width: int, title: str) -> str:
    head = f"+-- {title.strip()} "
    return head + "-" * max(0, width - len(head) - 1) + "+"


def _row(text: str, inner: int) -> str:
    return "|" + _fit(text, inner) + "|"


def slogan() -> str:
    """Pick a slogan by day, so runs on the same day agree."""
    from datetime import date

    return SLOGANS[date.today().toordinal() % len(SLOGANS)]


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------


@dataclass
class WorkState:
    tab: int = 0
    rings: list[Attempt] = field(default_factory=list)
    best_score: float = 0.0
    status: str = "idle"
    message: str = "press r to plant a task, or c to scan"
    task: str = ""
    model: str = ""
    persona: str = ""
    selected: int = 0
    crumb_report: Optional[CrumbReport] = None
    forks: list[dict] = field(default_factory=list)
    fork_source: str = ""
    snapshots: list[dict] = field(default_factory=list)
    splash: bool = True
    help_visible: bool = False
    input_kind: str = ""  # "" | "task" | "command"
    input_buffer: str = ""

    @property
    def tab_name(self) -> str:
        return TABS[self.tab]

    def ring(self) -> Optional[Attempt]:
        ordered = list(reversed(self.rings))
        if not ordered:
            return None
        return ordered[min(max(0, self.selected), len(ordered) - 1)]

    def rows(self) -> list[str]:
        """The left/list part of the body, one entry per line."""
        if self.tab == 0:
            scores = [ring.score for ring in reversed(self.rings)]
            best_index = scores.index(max(scores)) if scores else -1
            out: list[str] = []
            for position, ring in enumerate(reversed(self.rings)):
                glyph = "*" if position == best_index else (
                    "/" if ring.is_improvement else "|"
                )
                filled = max(0, min(BAR_WIDTH, int(round(ring.score * BAR_WIDTH))))
                bar = "#" * filled + "-" * (BAR_WIDTH - filled)
                marker = ">" if position == self.selected else " "
                out.append(
                    f"{marker}{glyph} ring {ring.iteration:<2} {ring.score:0.2f} {bar}"
                )
            return out

        if self.tab == 1:
            if self.crumb_report is None:
                return ["no scan yet. press c."]
            out = []
            for position, crumb in enumerate(self.crumb_report.crumbs[:60]):
                marker = ">" if position == self.selected else " "
                location = f"{crumb.path}:{crumb.line}" if crumb.line else crumb.path
                out.append(f"{marker}{crumb.kind:<16} {location}  {crumb.detail}")
            return out or ["no crumbs. clean tree."]

        if self.tab == 2:
            if not self.forks:
                return [f"no fork report. run: molt fork --out {FORKS_FILE.parent}"]
            out = []
            for position, fork in enumerate(self.forks):
                marker = ">" if position == self.selected else " "
                out.append(
                    f"{marker}{float(fork.get('score', 0)):4.1f}  "
                    f"{str(fork.get('name', '?'))[:28]:<28} "
                    f"[{str(fork.get('type', 'untyped'))[:12]}]"
                )
            return out

        if not self.snapshots:
            return [f"no snapshots in {SNAPSHOT_DIR}. press s to take one."]
        out = []
        for position, snap in enumerate(self.snapshots):
            marker = ">" if position == self.selected else " "
            out.append(
                f"{marker}{str(snap.get('name', '?'))[:34]:<34} "
                f"{int(snap.get('files', 0)):>4} files  "
                f"{str(snap.get('created', ''))[:19]}  {snap.get('label', '')}"
            )
        return out

    def detail(self) -> list[str]:
        """Extra lines for the selected item, shown under the list."""
        if self.tab == 0:
            ring = self.ring()
            if ring is None:
                return ["", "The tree is empty. r plants a task."]
            head = f"RING {ring.iteration}  score {ring.score:0.2f}"
            if ring.is_improvement:
                head += "  growth"
            return [head, f"why: {ring.reasoning or '(none)'}", "", "output:"] + _wrap(
                ring.output or "(empty)", 100
            )

        if self.tab == 1 and self.crumb_report is not None:
            proposal = self.crumb_report.proposals(3)
            if not proposal:
                return ["", "Nothing to propose. The tree is clean."]
            return ["proposals"] + [
                f"  {item['priority']:>2}  {item['action']:<7} {item['path']}  {item['reason']}"
                for item in proposal
            ]

        if self.tab == 2 and self.forks:
            fork = self.forks[min(self.selected, len(self.forks) - 1)]
            return ["", f"concept: {fork.get('concept', '')}", f"best for: {fork.get('best_for', '')}"]

        if self.tab == 3 and self.snapshots:
            snap = self.snapshots[min(self.selected, len(self.snapshots) - 1)]
            return ["", f"restore: molt snapshot restore {snap.get('name', '?')} --to ."]

        return []


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render_workbench(state: WorkState, width: int = 100, height: int = 30) -> list[str]:
    """Build the screen as ASCII lines of exactly ``width`` columns."""
    width = max(MIN_WIDTH, min(int(width), 200))
    height = max(MIN_HEIGHT, min(int(height), 60))
    inner = width - 2
    body_rows = height - 7

    lines = [_top(width, "MoLT workbench")]
    lines.append(_row(_header(state, inner), inner))
    lines.append(_row(_tab_bar(state), inner))
    lines.append("+" + "-" * inner + "+")

    body = _splash_body(width, body_rows) if state.splash else _body(state, inner, body_rows)
    for index in range(body_rows):
        lines.append(_row(body[index] if index < len(body) else "", inner))

    lines.append(_row(_input_line(state), inner))
    lines.append(_row(HINTS, inner))
    lines.append("+" + "-" * inner + "+")
    return lines[:height]


def _header(state: WorkState, inner: int = 0) -> str:
    parts = [
        "BUTTSCORP",
        state.tab_name,
        f"best {state.best_score:0.2f}",
        f"rings {len(state.rings)}",
    ]
    if state.model:
        parts.append(state.model)
    stem = " | ".join(parts)
    seed = " ".join(state.task.split()) or "(no seed)"

    for limit in (40, 24, 12, 0):
        text = f"{stem} | {_clip_words(seed, limit)}" if limit else stem
        if not inner or len(text) <= inner:
            return text
    return stem


def _clip_words(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",.;:")
    return cut or text[:limit]


def _tab_bar(state: WorkState) -> str:
    cells = []
    for index, name in enumerate(TABS):
        label = f"[{index + 1} {name}]" if index == state.tab else f" {index + 1} {name} "
        cells.append(label)
    return " ".join(cells)


def _body(state: WorkState, inner: int, rows: int) -> list[str]:
    if state.help_visible:
        return _wrap(
            "r plants a task. c scans for crumbs. s takes a snapshot. f loads "
            "forks. ! shows the ButtsCorp splash. : opens the command line. "
            "1-4 or Tab changes tab. j and k move. q quits.",
            inner,
        )[:rows]

    content = state.rows()
    detail = state.detail()
    room = max(1, rows - min(len(detail), max(1, rows // 3)))
    out = content[:room]

    if detail and len(out) < rows:
        out.append("")
        wrapped: list[str] = []
        for line in detail:
            wrapped.extend(_wrap(line, inner))
        out.extend(wrapped[: rows - len(out)])
    return out


def _splash_body(width: int, rows: int) -> list[str]:
    art = list(BUTTSCORP)
    block = [""] + art + ["", "   " + slogan(), "", "   [ any key ]", ""]
    if width - 2 < max(len(line) for line in art):
        block = ["", "   BUTTSCORP", "", "   " + slogan(), "", "   [ any key ]", ""]

    pad = max(0, (rows - len(block)) // 2)
    return [""] * pad + [line[: width - 2] for line in block]


def _input_line(state: WorkState) -> str:
    if state.input_kind == "task":
        return "> " + state.input_buffer + "_"
    if state.input_kind == "command":
        return ": " + state.input_buffer + "_"
    if state.splash:
        return "> welcome. any key starts the workbench"
    if state.status == "running":
        return "> growing... " + state.message
    if state.status == "error":
        return "> error: " + state.message
    return "> " + state.message


# ---------------------------------------------------------------------------
# Loading helpers
# ---------------------------------------------------------------------------


def load_forks(path: Path | str = FORKS_FILE) -> tuple[list[dict], str]:
    """Read a fork report. Returns (forks sorted by score, source note)."""
    source = Path(path)
    if not source.is_file():
        return [], ""
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [], f"could not read {source}"
    forks = data.get("forks") if isinstance(data, dict) else None
    if not isinstance(forks, list):
        return [], f"{source} has no fork list"
    clean = [fork for fork in forks if isinstance(fork, dict)]
    clean.sort(key=lambda fork: float(fork.get("score", 0) or 0), reverse=True)
    return clean, f"loaded {len(clean)} forks from {source}"


def load_snapshots(out_dir: Path | str = SNAPSHOT_DIR) -> list[dict]:
    """Snapshot summaries for the tab. Never raises."""
    out: list[dict] = []
    for snapshot in list_snapshots(out_dir):
        out.append(
            {
                "name": snapshot.name,
                "files": len(snapshot.entries),
                "created": snapshot.created,
                "label": snapshot.label,
            }
        )
    return out


# ---------------------------------------------------------------------------
# Curses shell
# ---------------------------------------------------------------------------


class WorkbenchApp:
    def __init__(
        self,
        state: WorkState,
        make_engine: Callable[[Callable[[Attempt], None]], MoltEngine],
        iterations: int = 3,
        forks_file: Path | str = FORKS_FILE,
        snapshot_dir: Path | str = SNAPSHOT_DIR,
    ) -> None:
        self.state = state
        self.make_engine = make_engine
        self.iterations = max(1, int(iterations))
        self.forks_file = Path(forks_file)
        self.snapshot_dir = Path(snapshot_dir)
        self.events: queue.Queue = queue.Queue()
        self.thread: Optional[threading.Thread] = None

    # -- engine -------------------------------------------------------------

    def start_run(self, task: str) -> None:
        task = task.strip()
        if not task:
            self.state.message = "type a task first"
            return
        if self.thread is not None and self.thread.is_alive():
            self.state.message = "a run is already growing"
            return
        self.state.task = task
        self.state.rings = []
        self.state.best_score = 0.0
        self.state.selected = 0
        self.state.tab = 0
        self.state.status = "running"
        self.state.message = "planting seed"
        self.thread = threading.Thread(target=self._work, args=(task,), daemon=True)
        self.thread.start()

    def _work(self, task: str) -> None:
        try:
            engine = self.make_engine(lambda attempt: self.events.put(("ring", attempt)))
            report = engine.run(task)
        except Exception as exc:
            self.events.put(("error", str(exc)))
            return
        self.events.put(("done", report))

    def drain(self) -> None:
        for _ in range(64):
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                return
            if kind == "ring":
                self.state.rings.append(payload)
                self.state.best_score = max(self.state.best_score, float(payload.score))
                self.state.selected = 0
                self.state.message = f"ring {payload.iteration} scored {payload.score:0.2f}"
            elif kind == "done":
                self.state.status = "done"
                self.state.message = (
                    f"{len(payload.attempts)} rings, best {payload.best_score:0.2f}"
                )
            elif kind == "error":
                self.state.status = "error"
                self.state.message = str(payload)

    # -- actions ------------------------------------------------------------

    def scan(self) -> None:
        self.state.crumb_report = scan_crumbs(["."], days=90)
        self.state.tab = 1
        self.state.selected = 0
        counts = self.state.crumb_report.counts
        self.state.message = f"{len(self.state.crumb_report.crumbs)} crumbs: " + (
            ", ".join(f"{key} {value}" for key, value in counts.items()) or "none"
        )

    def snapshot(self, label: str = "") -> None:
        try:
            taken = create_snapshot(["."], out_dir=self.snapshot_dir, label=label or "workbench")
        except SnapshotError as exc:
            self.state.message = f"snapshot failed: {exc}"
            return
        self.state.snapshots = load_snapshots(self.snapshot_dir)
        self.state.tab = 3
        self.state.selected = 0
        self.state.message = f"snapshot: {taken.archive}"

    def load_forks(self) -> None:
        self.state.forks, note = load_forks(self.forks_file)
        self.state.tab = 2
        self.state.selected = 0
        self.state.message = note or "no fork report yet"

    def run_command(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        head, _, tail = text.partition(" ")
        head = head.lower()
        if head == "run":
            self.start_run(tail)
        elif head == "crumbs":
            self.scan()
        elif head == "snap":
            self.snapshot(tail.strip())
        elif head == "fork":
            self.load_forks()
        elif head == "tab" and tail.strip().isdigit():
            self.state.tab = max(0, min(len(TABS) - 1, int(tail.strip()) - 1))
        elif head == "splash":
            self.state.splash = True
        elif head == "help":
            self.state.help_visible = True
        else:
            self.state.message = f"unknown command: {head}"

    # -- input --------------------------------------------------------------

    def handle(self, key: Any) -> bool:
        if self.state.splash:
            self.state.splash = False
            return True

        if self.state.input_kind:
            return self._handle_input(key)

        if key in ("q", "Q"):
            return False
        if key == "!":
            self.state.splash = True
            return True
        if key == ":":
            self.state.input_kind = "command"
            self.state.input_buffer = ""
            return True
        if key in ("r", "R"):
            self.state.input_kind = "task"
            self.state.input_buffer = ""
            return True
        if key in ("c", "C"):
            self.scan()
            return True
        if key in ("s", "S"):
            self.snapshot()
            return True
        if key in ("f", "F"):
            self.load_forks()
            return True
        if key == "?":
            self.state.help_visible = not self.state.help_visible
            return True
        if key == "\t":
            self.state.tab = (self.state.tab + 1) % len(TABS)
            self.state.selected = 0
            return True
        if key in ("1", "2", "3", "4"):
            self.state.tab = int(key) - 1
            self.state.selected = 0
            return True
        if key in ("j", "J"):
            self._move(1)
            return True
        if key in ("k", "K"):
            self._move(-1)
            return True
        return True

    def _handle_input(self, key: Any) -> bool:
        if key in ("\n", "\r"):
            kind = self.state.input_kind
            text = self.state.input_buffer
            self.state.input_kind = ""
            self.state.input_buffer = ""
            if kind == "task":
                self.start_run(text)
            else:
                self.run_command(text)
            return True
        if key == "\x1b":
            self.state.input_kind = ""
            self.state.input_buffer = ""
            return True
        if key in ("\x7f", "\b"):
            self.state.input_buffer = self.state.input_buffer[:-1]
            return True
        if isinstance(key, str) and len(key) == 1 and key.isprintable():
            if len(self.state.input_buffer) < 300:
                self.state.input_buffer += key
        return True

    def _move(self, delta: int) -> None:
        count = self._count()
        if count:
            self.state.selected = max(0, min(count - 1, self.state.selected + delta))

    def _count(self) -> int:
        if self.state.tab == 0:
            return len(self.state.rings)
        if self.state.tab == 1:
            report = self.state.crumb_report
            return len(report.crumbs) if report else 0
        if self.state.tab == 2:
            return len(self.state.forks)
        return len(self.state.snapshots)

    # -- drawing ------------------------------------------------------------

    def draw(self, stdscr: Any) -> None:
        import curses

        stdscr.erase()
        height, width = stdscr.getmaxyx()
        frame = render_workbench(self.state, width=width, height=height)
        for y, line in enumerate(frame):
            attr = curses.color_pair(0)
            stripped = line.strip(" |+")
            if "BUTTSCORP" in line or stripped.startswith("####"):
                attr = curses.color_pair(3) | curses.A_BOLD
            elif stripped.startswith("["):
                attr = curses.color_pair(2) | curses.A_BOLD
            elif stripped.startswith(">"):
                attr = curses.color_pair(1) | curses.A_BOLD
            elif self.state.status == "error" and stripped.startswith(">"):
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


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def make_engine_factory(
    config: Config,
    persona_text: str = "",
    offline: bool = False,
    allow_self_judge: bool = False,
    seed: Optional[int] = None,
) -> Callable[[Callable[[Attempt], None]], MoltEngine]:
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
    tab: int = 0,
    splash: bool = False,
    iterations: int = 3,
) -> str:
    """Run a dry pass and print one frame. No terminal needed."""
    state = WorkState(tab=max(0, min(len(TABS) - 1, tab)), model="dry-run", splash=splash)
    state.task = "preview of the workbench"
    engine = MoltEngine(
        DryRunLLM(),
        iterations=iterations,
        on_attempt=lambda attempt: state.rings.append(attempt),
    )
    report = engine.run(state.task)
    state.best_score = report.best_score
    state.status = "done"
    state.message = f"{len(report.attempts)} rings, best {report.best_score:0.2f}"
    if tab == 1:
        state.crumb_report = CrumbReport(crumbs=[])
    if tab == 2:
        state.forks, state.message = load_forks(FORKS_FILE), state.message
    if tab == 3:
        state.snapshots = load_snapshots(SNAPSHOT_DIR)
    return "\n".join(render_workbench(state, width=width, height=height))


def run(
    offline: bool = False,
    iterations: Optional[int] = None,
    persona: Optional[str] = None,
    judge_model: Optional[str] = None,
    allow_self_judge: bool = False,
    seed: Optional[int] = None,
) -> int:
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

    state = WorkState(model="dry-run" if offline else config.model,
                      persona=config.persona)
    app = WorkbenchApp(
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
        prog="molt-workbench", description="MoLT workbench - tabs over the engine"
    )
    parser.add_argument("--offline", action="store_true",
                        help="use the dry-run backend, no model call")
    parser.add_argument("--iters", type=int, default=None, help="rings per run")
    parser.add_argument("--persona", default=None, help="persona name or path")
    parser.add_argument("--preview", action="store_true",
                        help="print one frame and exit")
    parser.add_argument("--width", type=int, default=100, help="preview width")
    parser.add_argument("--height", type=int, default=30, help="preview height")
    parser.add_argument("--tab", type=int, default=1, choices=(1, 2, 3, 4))
    parser.add_argument("--splash", action="store_true", help="preview the splash")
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
            tab=args.tab - 1,
            splash=args.splash,
            iterations=args.iters or 3,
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
