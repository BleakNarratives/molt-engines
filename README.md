# MoLT

MoLT is a recursive improvement engine. It writes an attempt, scores it, keeps
the best one, and tries again. Around that loop sit a crumb catcher for stale
code, prompt forking, snapshots with rollback, and two terminal screens.

Python 3.10 or newer. Standard library only. No build step, no SDK, no
`requirements.txt`. The offline mode needs no model and no key.

## Quick start

```bash
git clone https://github.com/BleakNarratives/molt-engines.git
cd molt-engines

# The loop, with no model and no network:
python -m molt run "Write a binary search" --iters 5 --offline

# The workbench screen:
python -m molt tui --offline

# One frame, no terminal:
python -m molt tui --preview --splash
```

The project folder is the package root. Run the commands from the repository
root, or add it to `PYTHONPATH`.

## Commands

| Command | What it does |
|---|---|
| `run` | improve a task in N rings, with a score per ring |
| `replay` | re-send a recorded ring and compare the output hash |
| `fork` | generate child prompts from a parent prompt or the log |
| `persona` | list, show or export a persona as an Ollama Modelfile |
| `crumbs` | find stale files, markers, duplicates, broken syntax, ignored files |
| `snapshot` | capture a tree and restore it later |
| `tui` | open the workbench; `--classic` for the first screen |
| `prompt` | print a ButtsCorp shell prompt snippet |
| `audit` | inventory a tree and group near-duplicates |
| `doctor` | check the environment and the backend |
| `watchdog` | explain a traceback from stdin |

Full flags: `python -m molt <command> --help`.

## Backends

`MOLT_BACKEND=ollama` is the default and uses `MOLT_OLLAMA_HOST`
(default `http://localhost:11434`). `MOLT_BACKEND=openai` uses any
OpenAI-compatible `/chat/completions` endpoint, set with `MOLT_API_BASE`.

The API key is read from the environment, never from a file in the repo:
`MOLT_API_KEY`, `FIREWORKS_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`,
`CEREBRAS_API_KEY` or `TOGETHER_API_KEY`.

```bash
MOLT_BACKEND=openai \
MOLT_API_BASE=https://api.groq.com/openai/v1 \
MOLT_MODEL=llama-3.3-70b-versatile \
MOLT_JUDGE_MODEL=some-other-model \
python -m molt run "Explain black hole entropy" --iters 3
```

A real backend needs a second model for scoring. The engine refuses a judge
that is the writer, unless you pass `--allow-self-judge`, which records the
risk in the run manifest. The TUI has the same rule:
`molt tui --judge-model NAME`.

A free-tier key is still a key. Free endpoints have rate limits, and some log
requests for training. Read the provider's terms before sending private code.

## Reproducible runs

Every run writes `.molt/runs/<run_id>.json`: backend, model, endpoint,
temperature, timeout, base seed, per-ring seed, the full prompt and hashes of
the prompt and the output. Set a base seed to repeat a run:

```bash
python -m molt run "Write a binary search" --seed 42
python -m molt replay 20261209-161805-1ee00d --ring 1
```

`replay` exits 0 on an output hash match, 1 on a difference, 2 on a bad id.
The manifest holds no API key.

## Tests

```bash
python -m pytest -q
```

181 tests, no network, no model. They cover the engine, scoring, forks,
personas, crumbs, snapshots, both TUI renderers and the prompt snippet.

## Status

Working prototype, pushed to `main`. The offline backend is deterministic, so
its scores are flat by design. No live model run is verified in this
repository. See `ROADMAP.md` for what is next and what is missing.

## Docs

| File | Content |
|---|---|
| `ARCHITECTURE.md` | design, decisions, limits, milestone log |
| `ROADMAP.md` | next work, known gaps, risks |
| `MOLT_INVENTORY.md` | generated inventory of the staging archive |
| `QRD.md` | quick rundown for the next agent |
| `MRD.txt` | human rundown: needs, decisions, risks |
| `docs/agent_field_notes.md` | agent testimony about this session |
| `molt/prompts/prompt_forker.md` | the forking contract |
| `molt/personas/esoteric_helper.md` | the Esoteric Helper system prompt |
