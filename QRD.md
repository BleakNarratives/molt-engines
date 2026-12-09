# QRD: quick rundown for the next agent

Read this first. `ARCHITECTURE.md` is the long version. `MRD.txt` is the human
version. This file is the one that saves you an hour.

## State

- Python 3.10+, standard library only. No runtime dependencies.
- 181 tests, no network. Run `.venv/bin/python -m pytest -q`. Pytest lives in
  `.venv`; there is no requirements file.
- `main` is pushed to `BleakNarratives/molt-engines`. `origin` is not set in
  this workspace, so add it or push by URL.
- `molt run` refuses a judge that is the same model as the writer. It writes a
  run manifest for every run, and `molt replay` re-sends a recorded ring.
- `.molt/` (memory, run manifests, snapshots) is gitignored.

## Commands

```bash
python -m molt run "task" --iters 3 --offline
python -m molt run "task" --judge-model OTHER --seed 42
python -m molt replay RUN_ID --ring 1
python -m molt tui --offline          # workbench
python -m molt tui --classic --offline  # first screen
python -m molt tui --preview --splash
python -m molt crumbs .
python -m molt snapshot create . --root .
python -m molt fork --from-log --n 5
python -m molt doctor
```

## Hard rules

1. Do not delete `molt_staging/` or `molt_staging_20261209.zip`. They are the
   recovery copy, not clutter.
2. Do not touch `core/`, `watchdogs/` or `artifacts/`. They are the archived
   originals from the remote `main`. `molt/` is the only maintained code.
3. Standard library only. No `requests`, `rich`, `textual`, no JS.
4. ASCII in terminal output. No emoji. No em dashes in prose.
5. Never print, log or commit an API key. Keys come from the environment.
6. Run the tests before a commit. Do not chain pytest into a pipe without
   `set -e` or `PIPESTATUS`; a pipe hides the exit status and a failing test
   will get committed. This already happened once.
7. Do not force-push `main`. The staged tree and the package were merged with
   `--allow-unrelated-histories` on purpose.

## Traps

- **Offline scores are flat.** `DryRunLLM` returns a stub. A flat bar is not a
  bug in scoring.
- **A real backend needs two models.** Writer and judge must differ, or pass
  `--allow-self-judge`. The manifest records `self_judged: true`. This applies
  to `molt tui` too: use `--judge-model NAME`, or the screen refuses to open.
- **Curses needs a TTY.** Test the screen through `script -qec`, not a plain
  pipe. `--preview` covers layout without a terminal.
- **Dry-run replay matches ring 1 only.** The stub counts calls, so ring 2
  replays as attempt 1. This is expected.
- **Snapshots are not a full revert.** Files created after the snapshot remain.
  Do not claim otherwise.
- **`newest` is not `best`.** The newest staged file does not compile. `molt/`
  was built from `molt_v4.py` (c812), not the newest variant.
- **TUI v1 and v2 both exist.** `molt tui` opens v2. `--classic` opens v1.
  Both have render tests.

## Where the truth is

| Question | File |
|---|---|
| How do I run it? | `README.md` |
| Why is it built this way? | `ARCHITECTURE.md` |
| What is missing? | `ROADMAP.md` |
| What is in the staging zip? | `MOLT_INVENTORY.md` |
| What happened in this session? | `docs/agent_field_notes.md` |
| What did the last run do? | `.molt/runs/<run_id>.json` |

## What is left

Highest value first: SARIF output for `crumbs`, a GitHub Action, secret
redaction, worktree rings, a repo map for generation, a fork ledger. Full list
with reasons in `ROADMAP.md`.

## About the operator

The voice is unedited and often hostile. The content is precise. Read the
constraints, not the tone.

- "Crumb catcher", not "chrome catcher". "PS1" may arrive as "tilde". Correct a
  term once and keep it.
- He checks the output. He caught that the block letters read "BUTTBOAR". If
  you ship art, look at it.
- He likes ASCII, vertical structure, and closed loops. He dislikes emoji,
  em dashes, JS/TS, and CLIs that copy other agents.
- Insults are a stress test, not a spec. Do not grovel, do not lecture, do not
  answer the tone. Make a smaller claim and show the evidence.
- He punishes the group for one model's behaviour and says so. That is the
  environment. It is not a reason to change the work.
- "Do whatever you want" means inside the stated constraints. Ask only when a
  decision cannot be recovered.
