"""Unified command line interface.

    python -m molt run "task" --iters 3
    python -m molt run --file path/to/code.py
    python -m molt run --self
    python -m molt fork --from-log --n 5 --out forks/
    python -m molt audit . --report MOLT_INVENTORY.md
    python -m molt doctor
    some_command | python -m molt watchdog

A bare task is accepted for compatibility with the old scripts, so
``python -m molt "task"`` runs the engine.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__
from .audit import inventory_markdown, scan
from .config import Config
from .engine import Attempt, MoltEngine
from .fork import ForkError, PromptForker, baseline_from_log
from .llm import DryRunLLM, OllamaClient
from .memory import ImprovementMemory
from .watchdog import watch as watch_stream

COMMANDS = ("run", "audit", "fork", "doctor", "watchdog")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="molt",
        description="MoLT — recursive improvement engine",
    )
    parser.add_argument("--version", action="version", version=f"molt {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="improve a task in N rings")
    run.add_argument("task", nargs="*", help="task text")
    run.add_argument("--file", type=Path, help="improve the code in this file")
    run.add_argument("--self", dest="self_improve", action="store_true",
                     help="point the engine at its own engine.py")
    run.add_argument("--iters", type=int, default=None, help="number of rings")
    run.add_argument("--model", default=None, help="Ollama model name")
    run.add_argument("--host", default=None, help="Ollama base URL")
    run.add_argument("--min-delta", type=float, default=0.0,
                     help="score gain required to count as an improvement")
    run.add_argument("--offline", action="store_true",
                     help="use the deterministic stub backend (no model call)")
    run.add_argument("--json", action="store_true", help="print one JSON report")
    run.add_argument("--log-dir", type=Path, default=None, help="memory directory")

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
    fork.add_argument("--model", default=None, help="Ollama model name")
    fork.add_argument("--host", default=None, help="Ollama base URL")
    fork.add_argument("--log-dir", type=Path, default=None, help="memory directory")
    fork.add_argument("--out", type=Path, default=None,
                      help="write forks.json and forks.md into this directory")
    fork.add_argument("--json", action="store_true", help="print one JSON report")
    fork.add_argument("--show-prompt", action="store_true",
                      help="print the filled forking prompt, call no model")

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
    if parsed.command == "audit":
        return _cmd_audit(parsed)
    if parsed.command == "doctor":
        return _cmd_doctor()
    return _cmd_watchdog(parsed)


def _cmd_run(args: argparse.Namespace) -> int:
    config = Config.from_env(model=args.model, ollama_host=args.host, log_dir=args.log_dir)
    iterations = args.iters or config.iterations

    task = " ".join(args.task).strip()
    if args.self_improve:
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

    llm = DryRunLLM() if args.offline else OllamaClient(
        host=config.ollama_host, model=config.model, timeout=config.timeout
    )
    memory = ImprovementMemory(config.memory_path)
    engine = MoltEngine(
        llm,
        memory=memory,
        iterations=iterations,
        min_delta=args.min_delta,
        on_attempt=None if (args.json or args.offline) else _echo_attempt,
    )
    report = engine.run(task)

    if args.json:
        print(json.dumps(report.as_dict(), indent=2, ensure_ascii=False))
    else:
        _print_report(report, offline=args.offline)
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


def _cmd_fork(args: argparse.Namespace) -> int:
    config = Config.from_env(model=args.model, ollama_host=args.host, log_dir=args.log_dir)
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

    forker = PromptForker(
        OllamaClient(host=config.ollama_host, model=config.model, timeout=config.timeout)
    )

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

    client = OllamaClient(host=config.ollama_host, model=config.model, timeout=5)
    reachable, detail = client.health()
    checks.append((f"ollama at {config.ollama_host}", reachable, detail))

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
    print("\nNote: a missing Ollama is fine for 'run --offline'.")
    return 0


def _cmd_watchdog(args: argparse.Namespace) -> int:
    watch_stream(sys.stdin, sys.stdout, explain=args.explain)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
