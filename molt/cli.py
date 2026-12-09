"""Unified command line interface.

    python -m molt run "task" --iters 3 --persona esoteric_helper
    python -m molt run --backend openai --model accounts/fireworks/models/llama-v3p1-8b-instruct
    python -m molt fork --from-log --n 5 --out forks/
    python -m molt persona --list
    python -m molt persona --export modelfiles/esoteric_helper.Modelfile
    python -m molt audit . --report MOLT_INVENTORY.md
    some_command | python -m molt watchdog

A bare task is accepted for compatibility with the old scripts, so
``python -m molt "task"`` runs the engine.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .audit import inventory_markdown, scan
from .config import Config
from .crumbs import (
    load_touches,
    proposal_task,
    run_raters,
    scan_crumbs,
    write_events,
)
from .engine import Attempt, MoltEngine
from .fork import ForkError, PromptForker, baseline_from_log
from .llm import DryRunLLM, LLMError, build_client
from .memory import ImprovementMemory
from .persona import PersonaError, list_personas, load_persona, modelfile_text
from .judge import build_judge
from .prompt import ps1_snippet
from .runs import load_run, replay_ring
from .snapshot import (
    DEFAULT_DIR as SNAPSHOT_DIR,
    SnapshotError,
    create_snapshot,
    list_snapshots,
    resolve_snapshot,
    restore_snapshot,
)
from .watchdog import watch as watch_stream

COMMANDS = (
    "run", "replay", "fork", "persona", "crumbs", "snapshot", "tui", "prompt",
    "audit", "doctor", "watchdog",
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="molt",
        description="MoLT: recursive improvement engine",
    )
    parser.add_argument("--version", action="version", version=f"molt {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="improve a task in N rings")
    run.add_argument("task", nargs="*", help="task text")
    run.add_argument("--file", type=Path, help="improve the code in this file")
    run.add_argument("--self", dest="self_improve", action="store_true",
                     help="point the engine at its own engine.py")
    run.add_argument("--iters", type=int, default=None, help="number of rings")
    run.add_argument("--model", default=None, help="model name")
    run.add_argument("--backend", default=None, help="ollama (default) or openai")
    run.add_argument("--host", default=None, help="Ollama base URL")
    run.add_argument("--api-base", default=None,
                     help="OpenAI-compatible base URL, e.g. https://api.groq.com/openai/v1")
    run.add_argument("--persona", default=None,
                     help="persona name or path, e.g. esoteric_helper")
    run.add_argument("--min-delta", type=float, default=0.0,
                     help="score gain required to count as an improvement")
    run.add_argument("--offline", action="store_true",
                     help="use the deterministic stub backend (no model call)")
    run.add_argument("--json", action="store_true", help="print one JSON report")
    run.add_argument("--log-dir", type=Path, default=None, help="memory directory")
    run.add_argument("--from-crumbs", action="store_true",
                     help="improve the most urgent crumb in the tree")
    run.add_argument("--crumbs-days", type=int, default=90,
                     help="staleness window for --from-crumbs")
    run.add_argument("--judge-model", default=None,
                     help="separate model for scoring (or set MOLT_JUDGE_MODEL)")
    run.add_argument("--allow-self-judge", action="store_true",
                     help="let the writer model judge itself; recorded in the manifest")
    run.add_argument("--seed", type=int, default=None,
                     help="base seed; ring N uses seed + N - 1")
    run.add_argument("--temperature", type=float, default=None,
                     help="sampling temperature (default 0.7)")

    replay = subparsers.add_parser("replay", help="re-send a recorded ring and compare hashes")
    replay.add_argument("run", help="run id or path to a manifest JSON")
    replay.add_argument("--ring", type=int, default=None,
                        help="ring number (default: the best ring)")
    replay.add_argument("--offline", action="store_true", help="use the dry-run stub")
    replay.add_argument("--json", action="store_true", help="print one JSON result")
    replay.add_argument("--log-dir", type=Path, default=None, help="memory directory")

    fork = subparsers.add_parser("fork", help="generate prompt forks from a baseline")
    fork.add_argument("--prompt", help="baseline prompt text")
    fork.add_argument("--file", type=Path, help="read the baseline prompt from a file")
    fork.add_argument("--from-log", action="store_true",
                      help="use the best task in the improvement log (default)")
    fork.add_argument("--task", default="",
                      help="log selector: a task key, or text to match in the task")
    fork.add_argument("--n", type=int, default=5, help="number of forks")
    fork.add_argument("--topic", default="", help="optional topic or domain")
    fork.add_argument("--audience", default="", help="optional target audience")
    fork.add_argument("--model", default=None, help="model name")
    fork.add_argument("--backend", default=None, help="ollama (default) or openai")
    fork.add_argument("--host", default=None, help="Ollama base URL")
    fork.add_argument("--api-base", default=None, help="OpenAI-compatible base URL")
    fork.add_argument("--persona", default=None, help="persona name or path")
    fork.add_argument("--log-dir", type=Path, default=None, help="memory directory")
    fork.add_argument("--out", type=Path, default=None,
                      help="write forks.json and forks.md into this directory")
    fork.add_argument("--json", action="store_true", help="print one JSON report")
    fork.add_argument("--show-prompt", action="store_true",
                      help="print the filled forking prompt, call no model")

    persona = subparsers.add_parser("persona", help="list, show or export a persona")
    persona.add_argument("--list", action="store_true", help="list built-in personas")
    persona.add_argument("--name", default="", help="persona name or path")
    persona.add_argument("--export", type=Path, default=None,
                         help="write an Ollama Modelfile to this path")
    persona.add_argument("--base-model", default="llama3.2:1b",
                         help="FROM model for the Modelfile")

    crumbs = subparsers.add_parser("crumbs", help="find what has gone stale in a tree")
    crumbs.add_argument("roots", nargs="*", default=["."], help="directories to scan")
    crumbs.add_argument("--days", type=int, default=90,
                        help="age in days before a file counts as stale")
    crumbs.add_argument("--events", type=Path, default=None,
                        help="append JSON lines here, for an event bus")
    crumbs.add_argument("--json", action="store_true", help="print one JSON report")
    crumbs.add_argument("--fail-on-found", action="store_true",
                        help="exit 1 when any crumb is found")
    crumbs.add_argument("--touches", type=Path, default=None,
                        help="JSON-lines touch log; flags files the swarm stopped using")
    crumbs.add_argument("--abandoned-days", type=int, default=180,
                        help="attention window for --touches")
    crumbs.add_argument("--rater", action="append", default=[],
                        help="external checker as NAME=COMMAND, repeatable")
    crumbs.add_argument("--proposals", type=int, default=0,
                        help="print the top N proposals")

    snap = subparsers.add_parser("snapshot", help="capture a tree, restore it later")
    snap_sub = snap.add_subparsers(dest="snapshot_action", required=True)

    snap_create = snap_sub.add_parser("create", help="write a snapshot zip")
    snap_create.add_argument("paths", nargs="*", default=["."])
    snap_create.add_argument("--out", type=Path, default=SNAPSHOT_DIR)
    snap_create.add_argument("--root", type=Path, default=Path("."))
    snap_create.add_argument("--label", default="")

    snap_list = snap_sub.add_parser("list", help="list snapshots")
    snap_list.add_argument("--out", type=Path, default=SNAPSHOT_DIR)

    snap_restore = snap_sub.add_parser("restore", help="compare or write a snapshot back")
    snap_restore.add_argument("name", help="snapshot name or path")
    snap_restore.add_argument("--out", type=Path, default=SNAPSHOT_DIR)
    snap_restore.add_argument("--to", type=Path, default=Path("."))
    snap_restore.add_argument("--apply", action="store_true",
                              help="write files; without this it is a dry run")
    snap_restore.add_argument("--force", action="store_true",
                              help="overwrite files that changed since the snapshot")
    snap_restore.add_argument("--json", action="store_true")

    tui = subparsers.add_parser("tui", help="greenhouse: watch a task grow")
    tui.add_argument("--offline", action="store_true",
                     help="use the dry-run backend, no model call")
    tui.add_argument("--iters", type=int, default=None, help="rings per run")
    tui.add_argument("--persona", default=None, help="persona name or path")
    tui.add_argument("--preview", action="store_true",
                     help="print one frame and exit, no terminal needed")
    tui.add_argument("--width", type=int, default=100, help="preview width")
    tui.add_argument("--height", type=int, default=30, help="preview height")
    tui.add_argument("--tab", type=int, default=1, choices=(1, 2, 3, 4),
                     help="preview tab")
    tui.add_argument("--splash", action="store_true", help="preview the splash")
    tui.add_argument("--classic", action="store_true",
                     help="use the first greenhouse screen instead of the workbench")
    tui.add_argument("--judge-model", default=None,
                     help="separate model for scoring (or set MOLT_JUDGE_MODEL)")
    tui.add_argument("--allow-self-judge", action="store_true",
                     help="let the writer model judge itself")
    tui.add_argument("--seed", type=int, default=None, help="base seed")

    prompt = subparsers.add_parser("prompt", help="print a ButtsCorp shell prompt")
    prompt.add_argument("--plain", action="store_true", help="no colour escapes")
    prompt.add_argument("--write", type=Path, default=None,
                        help="write the snippet to this file instead of stdout")

    audit = subparsers.add_parser("audit", help="inventory and de-duplicate files")
    audit.add_argument("roots", nargs="*", default=["."], help="directories to scan")
    audit.add_argument("--report", type=Path, default=Path("MOLT_INVENTORY.md"))
    audit.add_argument("--quiet", action="store_true", help="write no console summary")

    subparsers.add_parser("doctor", help="check environment and backend")

    watchdog = subparsers.add_parser("watchdog", help="explain tracebacks on stdin")
    watchdog.add_argument("--no-explain", dest="explain", action="store_false",
                          help="pass the stream through unchanged")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        build_parser().print_help()
        return 2
    if args[0] in ("-h", "--help"):
        build_parser().print_help()
        return 0
    if args[0] not in COMMANDS:
        args.insert(0, "run")

    parsed = build_parser().parse_args(args)
    if parsed.command == "run":
        return _cmd_run(parsed)
    if parsed.command == "fork":
        return _cmd_fork(parsed)
    if parsed.command == "persona":
        return _cmd_persona(parsed)
    if parsed.command == "crumbs":
        return _cmd_crumbs(parsed)
    if parsed.command == "snapshot":
        return _cmd_snapshot(parsed)
    if parsed.command == "tui":
        return _cmd_tui(parsed)
    if parsed.command == "prompt":
        return _cmd_prompt(parsed)
    if parsed.command == "replay":
        return _cmd_replay(parsed)
    if parsed.command == "audit":
        return _cmd_audit(parsed)
    if parsed.command == "doctor":
        return _cmd_doctor()
    return _cmd_watchdog(parsed)


def _cmd_run(args: argparse.Namespace) -> int:
    config = Config.from_env(
        model=args.model,
        ollama_host=args.host,
        backend=args.backend,
        api_base=args.api_base,
        persona=args.persona,
        judge_model=args.judge_model,
        temperature=args.temperature,
        seed=args.seed,
        log_dir=args.log_dir,
    )
    iterations = args.iters or config.iterations

    task = " ".join(args.task).strip()
    if args.from_crumbs:
        crumbs_report = scan_crumbs(["."], days=args.crumbs_days)
        picked = proposal_task(crumbs_report)
        if picked is None:
            print("error: the crumb catcher found nothing to work on", file=sys.stderr)
            return 2
        source_path, task = picked
        if not args.json:
            print(f"from crumbs: {source_path}")
    elif args.self_improve:
        source = Path(__file__).with_name("engine.py").read_text(encoding="utf-8")
        task = (
            "Improve this code — name concrete weaknesses and give specific "
            f"enhancements:\n\n{source[:4000]}"
        )
    elif args.file:
        path = Path(args.file)
        if not path.exists():
            print(f"error: file not found: {path}", file=sys.stderr)
            return 2
        body = path.read_text(encoding="utf-8", errors="ignore")
        task = f"Analyze and improve this code from {path.name}:\n\n{body[:4000]}"
    elif not task:
        print("error: give a task, --file PATH, or --self", file=sys.stderr)
        return 2

    persona_text = ""
    if config.persona:
        try:
            persona_text = load_persona(config.persona)
        except PersonaError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    if args.offline:
        llm = DryRunLLM()
        judge = None
    else:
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
        except LLMError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        try:
            judge = build_judge(config, llm)
        except LLMError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    memory = ImprovementMemory(config.memory_path)
    try:
        engine = MoltEngine(
            llm,
            judge=judge,
            memory=memory,
            iterations=iterations,
            min_delta=args.min_delta,
            persona=persona_text,
            on_attempt=None if (args.json or args.offline) else _echo_attempt,
            run_dir=config.runs_dir,
            allow_self_judge=args.allow_self_judge,
            seed=config.seed,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    report = engine.run(task)

    if args.json:
        print(json.dumps(report.as_dict(), indent=2, ensure_ascii=False))
    else:
        _print_report(report, offline=args.offline)
        if report.run_path:
            print(f" run manifest: {report.run_path}")
    return 0 if report.attempts else 1


def _echo_attempt(attempt: Attempt) -> None:
    tag = " *improvement*" if attempt.is_improvement else ""
    print(f"  ring {attempt.iteration}: score {attempt.score:.2f}{tag}")
    if attempt.reasoning:
        print(f"    {attempt.reasoning[:160]}")


def _print_report(report, offline: bool = False) -> None:
    print("\n" + "=" * 60)
    print(f" rings: {len(report.attempts)} | improvements: {report.improvements} "
          f"| best score: {report.best_score:.2f}")
    if report.errors:
        print(" errors:")
        for error in report.errors:
            print(f"   - {error}")
    if offline:
        print(" note: offline stub backend, output is not a real improvement")
    print("=" * 60)
    print("\nBEST OUTPUT\n")
    print(report.best_output or "(none)")
    print()


def _cmd_replay(args: argparse.Namespace) -> int:
    config = Config.from_env(log_dir=args.log_dir)
    try:
        manifest = load_run(args.run, config.runs_dir)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    try:
        ring = manifest.best_ring() if args.ring is None else manifest.ring(args.ring)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    offline = args.offline or manifest.backend == "dry-run"
    if offline:
        client = DryRunLLM()
    else:
        try:
            client = build_client(
                manifest.backend or config.backend,
                host=manifest.endpoint or config.ollama_host,
                model=manifest.model,
                timeout=manifest.timeout or config.timeout,
                api_base=manifest.endpoint or config.api_base,
                api_key=config.api_key,
                temperature=manifest.temperature,
            )
        except LLMError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    try:
        result = replay_ring(manifest, ring.iteration, client)
    except (LLMError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"run {result['run_id']} ring {result['ring']} "
              f"model {result['model']} seed {result['seed']}")
        print(f" output hash: {'MATCH' if result['match'] else 'DIFFERS'}")
        print(f" expected {result['expected_sha'][:16]}  actual {result['actual_sha'][:16]}")
        if not result["match"] and offline:
            print(" note: the dry-run stub counts its calls, so only ring 1 can match")
    return 0 if result["match"] else 1


def _cmd_fork(args: argparse.Namespace) -> int:
    config = Config.from_env(
        model=args.model,
        ollama_host=args.host,
        backend=args.backend,
        api_base=args.api_base,
        persona=args.persona,
        log_dir=args.log_dir,
    )
    baseline = ""
    source: dict = {}

    if args.prompt:
        baseline = args.prompt
    elif args.file:
        path = Path(args.file)
        if not path.exists():
            print(f"error: file not found: {path}", file=sys.stderr)
            return 2
        baseline = path.read_text(encoding="utf-8", errors="ignore")
    else:
        memory = ImprovementMemory(config.memory_path)
        try:
            baseline, source = baseline_from_log(memory, args.task)
        except ForkError as exc:
            print(f"error: {exc}", file=sys.stderr)
            print("hint: pass --prompt, --file, or run the engine first", file=sys.stderr)
            return 2
        if not args.json:
            print(f"baseline from log: score {float(source.get('score', 0)):.2f} "
                  f"at {source.get('timestamp', '?')}")

    persona_text = ""
    if config.persona:
        try:
            persona_text = load_persona(config.persona)
        except PersonaError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    try:
        llm = build_client(
            config.backend,
            host=config.ollama_host,
            model=config.model,
            timeout=config.timeout,
            api_base=config.api_base,
            api_key=config.api_key,
        )
    except LLMError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    forker = PromptForker(llm, persona=persona_text)

    if args.show_prompt:
        try:
            print(forker.build(baseline, args.n, args.topic, args.audience))
        except ForkError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        return 0

    try:
        report = forker.generate(baseline, args.n, args.topic, args.audience)
    except ForkError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report.as_dict(), indent=2, ensure_ascii=False))
    else:
        print(f"\nforks: {len(report.forks)} | model: {report.model or config.model}")
        for fork in report.forks:
            print(f"  {fork.score:>4.1f}/10  {fork.name}  [{fork.type or 'untyped'}]")
        if report.top_five:
            print("\n top five: " + ", ".join(report.top_five))

    if args.out:
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "forks.json").write_text(
            json.dumps(report.as_dict(), indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (out_dir / "forks.md").write_text(report.markdown(), encoding="utf-8")
        print(f"\nwritten: {out_dir / 'forks.json'} and {out_dir / 'forks.md'}")

    return 0


def _cmd_persona(args: argparse.Namespace) -> int:
    if args.list:
        for name in list_personas():
            print(name)
        return 0

    try:
        text = load_persona(args.name)
    except PersonaError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.export:
        try:
            body = modelfile_text(text, base_model=args.base_model)
        except PersonaError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        path = Path(args.export)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        print(f"written: {path}")
        print(f"build it with: ollama create molt-persona -f {path}")
        return 0

    print(text)
    return 0


def _cmd_crumbs(args: argparse.Namespace) -> int:
    roots = [Path(root) for root in (args.roots or ["."])]

    touches = None
    if args.touches:
        try:
            touches = load_touches(args.touches)
        except OSError as exc:
            print(f"error: cannot read touch log: {exc}", file=sys.stderr)
            return 2

    rater_crumbs, rater_notes = run_raters(args.rater or [])
    report = scan_crumbs(
        roots,
        days=args.days,
        touches=touches,
        abandoned_days=args.abandoned_days,
    )
    report.crumbs.extend(rater_crumbs)
    report.crumbs.sort(key=lambda crumb: (crumb.kind, crumb.path, crumb.line))
    report.rater_notes.extend(rater_notes)

    if args.json:
        print(json.dumps(report.as_dict(), indent=2, ensure_ascii=True))
    else:
        print(report.text())

    if args.proposals and not args.json:
        print("proposals")
        for proposal in report.proposals(args.proposals):
            print(
                f"  {proposal['priority']:>2}  {proposal['action']:<7} "
                f"{proposal['path']}  {proposal['reason']}"
            )

    if args.events:
        written = write_events(report, args.events)
        if not args.json:
            print(f"events: {written} written to {args.events}")

    if args.fail_on_found and not report.clean:
        return 1
    return 0


def _cmd_tui(args: argparse.Namespace) -> int:
    if args.classic:
        from .tui import preview, run as run_tui

        if args.preview:
            print(preview(
                width=args.width,
                height=args.height,
                iterations=args.iters or 5,
                persona=args.persona or "",
            ))
            return 0
        return run_tui(
            offline=args.offline,
            iterations=args.iters,
            persona=args.persona,
            judge_model=args.judge_model,
            allow_self_judge=args.allow_self_judge,
            seed=args.seed,
        )

    from .tui2 import preview as preview2, run as run_workbench

    if args.preview:
        print(preview2(
            width=args.width,
            height=args.height,
            tab=args.tab - 1,
            splash=args.splash,
            iterations=args.iters or 3,
        ))
        return 0
    return run_workbench(
        offline=args.offline,
        iterations=args.iters,
        persona=args.persona,
        judge_model=args.judge_model,
        allow_self_judge=args.allow_self_judge,
        seed=args.seed,
    )


def _cmd_prompt(args: argparse.Namespace) -> int:
    snippet = ps1_snippet(color=not args.plain)
    if args.write:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(snippet, encoding="utf-8")
        print(f"written: {args.write}")
        print(f"then: source {args.write}")
        return 0
    print(snippet, end="")
    return 0


def _cmd_snapshot(args: argparse.Namespace) -> int:
    if args.snapshot_action == "create":
        try:
            snapshot = create_snapshot(
                args.paths or ["."], out_dir=args.out, label=args.label, root=args.root
            )
        except SnapshotError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"snapshot: {snapshot.archive}")
        print(f"files: {len(snapshot.entries)} | bytes: {snapshot.total_bytes}")
        print(f"restore with: python -m molt snapshot restore {snapshot.name}")
        return 0

    if args.snapshot_action == "list":
        snapshots = list_snapshots(args.out)
        if not snapshots:
            print(f"no snapshots in {args.out}")
            return 0
        for snapshot in snapshots:
            label = f"  {snapshot.label}" if snapshot.label else ""
            print(
                f"{snapshot.name:<34} {len(snapshot.entries):>4} files  "
                f"{snapshot.created}{label}"
            )
        return 0

    try:
        snapshot = resolve_snapshot(args.name, args.out)
        report = restore_snapshot(
            snapshot, target_root=args.to, apply=args.apply, force=args.force
        )
    except SnapshotError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report.as_dict(), indent=2))
    else:
        print(report.text())
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    roots = [Path(root) for root in (args.roots or ["."])]
    records = scan(roots)
    report = inventory_markdown(records)
    args.report.write_text(report, encoding="utf-8")
    if not args.quiet:
        broken = [record for record in records if record.syntax not in ("ok", "n/a")]
        print(f"scanned roots: {', '.join(str(root) for root in roots)}")
        print(f"files matched: {len(records)} | unique: {len({r.digest for r in records})}")
        print(f"python files with syntax errors: {len(broken)}")
        print(f"report written: {args.report}")
    return 0


def _cmd_doctor() -> int:
    config = Config.from_env()
    checks: list[tuple[str, bool, str]] = []

    py_ok = sys.version_info >= (3, 9)
    checks.append(("python >= 3.9", py_ok, sys.version.split()[0]))

    checks.append((
        "model key",
        bool(config.api_key) or not config.uses_api,
        "set" if config.api_key else ("missing — set MOLT_API_KEY" if config.uses_api else "not needed for ollama"),
    ))

    try:
        client = build_client(
            config.backend,
            host=config.ollama_host,
            model=config.model,
            timeout=config.timeout,
            api_base=config.api_base,
            api_key=config.api_key,
        )
    except LLMError as exc:
        checks.append((f"backend {config.backend}", False, str(exc)))
        client = None
    if client is not None:
        reachable, detail = client.health()
        checks.append((f"backend {config.backend} at {config.api_base if config.uses_api else config.ollama_host}",
                       reachable, detail))

    model_ok = True
    model_detail = config.model
    if config.uses_api and ":" in config.model and "/" not in config.model:
        model_ok = False
        model_detail = f"{config.model} looks like an Ollama tag; set MOLT_MODEL"
    checks.append(("model name", model_ok, model_detail))

    persona_ok = True
    persona_detail = "none"
    if config.persona:
        try:
            text = load_persona(config.persona)
            persona_detail = f"{config.persona} ({len(text)} chars)"
        except PersonaError as exc:
            persona_ok = False
            persona_detail = str(exc)
    checks.append(("persona", persona_ok, persona_detail))

    log_dir = Path(config.log_dir)
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        probe = log_dir / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        writable, write_detail = True, str(log_dir.resolve())
    except OSError as exc:
        writable, write_detail = False, str(exc)
    checks.append(("log directory writable", writable, write_detail))

    memory = ImprovementMemory(config.memory_path)
    entries = memory.entries()
    checks.append(("memory readable", True, f"{len(entries)} entries at {config.memory_path}"))

    for label, ok, detail in checks:
        mark = "ok  " if ok else "warn"
        print(f"[{mark}] {label}: {detail}")
    print("\nNote: 'run --offline' needs no backend at all.")
    return 0


def _cmd_watchdog(args: argparse.Namespace) -> int:
    watch_stream(sys.stdin, sys.stdout, explain=args.explain)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
