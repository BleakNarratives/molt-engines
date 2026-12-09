# MoLT roadmap

Status: 9 December 2026. `main`, 181 tests, no live model run.

This file is the honest list: what shipped, what is next, and what is missing.
Items are ordered by trust first, reach second.

## Done

- One `molt/` package built from 33 staged files. Four broken variants found
  and set aside, never deleted.
- Improvement loop, tolerant score parser, heuristic fallback, JSONL memory.
- Prompt forking with a fixed JSON contract and a tolerant parser.
- Persona loader, Ollama Modelfile export, OpenAI-compatible client.
- Crumb catcher: stale files, markers, device paths, duplicates, broken syntax,
  attention window, external raters, proposals.
- `run --from-crumbs`, so a finding becomes work.
- Snapshots with dry-run restore, `--force`, zip-slip and digest guards.
- Two TUI screens: greenhouse (`--classic`) and workbench (tabs, command line,
  ButtsCorp splash).
- `molt prompt` for the matching shell prompt.
- Judge/writer guard: a real backend refuses to let the writer grade itself.
- Per-run manifest: backend, model, endpoint, temperature, timeout, base seed,
  ring seed, prompt, prompt hash, output hash.
- `molt replay RUN_ID --ring N` re-sends a recorded ring and compares hashes.
- Retry with jitter for 408, 425, 429, 5xx, timeout and connection errors.
- Both TUI screens accept a separate judge model, check the guard before
  curses starts, and write run manifests.
- 181 tests, no network. Pushed to `main` as a merge, no force.

## Next: v0.2, finish the trust layer

1. **Budget.** Max tokens and max wall clock per run. Retries are bounded; the
   bill is not.
2. **SARIF output** for `crumbs`, so GitHub code scanning renders the report
   with no extra service.
3. **Secret hygiene.** Ignore list for `.env` and key files, redaction on write,
   `molt doctor --leaks`.
4. **Manifest index.** `molt runs list` and a score-over-time view, so replay
   IDs are easy to find.

## Then: v0.3, reach

7. **`molt serve`**: local HTTP API, stable JSON schema. The CLI becomes one
   client among several.
8. **GitHub Action**: crumbs on every pull request, optional
   `run --from-crumbs` on a branch and a PR with the best ring.
9. **Worktree rings.** Each ring runs in a `git worktree`; the best one is a
   branch, not a zip.
10. **Repo map.** `ast` symbols plus ripgrep retrieval of the most relevant
    files, injected into the generation prompt.
11. **Fork ledger.** Append-only prompt hash to score history, with a bandit
    for the next variant instead of a coin flip.

## Later: v1.0

- Plug-in checkers (`--checker NAME=CMD`) so non-Python trees work.
- Packaging with a console entry point, so `pip install` gives `molt`.
- Org-wide memory across repos, with a clear data boundary.
- A fixed benchmark: 20 tasks, human ratings, published scores.

## Not done (the honest list)

- No live model call has been made here. Every score is from the stub or from
  scripted responses. Model quality is unmeasured.
- No CI workflow. The tests pass locally only.
- No packaging, no `pyproject.toml`, no PyPI.
- No token or wall-clock budget. Retries exist; a cost cap does not.
- Snapshot restore is not a true revert. Files created after the snapshot stay
  in place; only captured files are restored.
- Secret scanning and redaction are not implemented. `.molt/` is gitignored,
  but snapshots and event logs can still contain private text.
- The second TUI was checked through a pseudo-terminal before the banner fix.
  The final banner was checked in `--preview` output, not by eye in curses.
- Windows is untested. The curses path is assumed to work there; it may not.
- No LICENSE file and no CONTRIBUTING guide.
- `core/` and the root copies duplicate the package content. Left in place on
  purpose; deleting evidence needs an explicit decision.
- Fork quality depends on a live model. The parser is tested; the output is not.
- No accessibility pass on the TUI: no colorless mode, no screen-reader plan.
- No performance numbers. A ring costs two model calls plus file IO; no
  measurement of time or tokens is recorded.

## Risks

| Risk | Effect | Mitigation |
|---|---|---|
| Judge equals writer | Scores drift up, decisions get worse | Built-in guard; `--allow-self-judge` is recorded in the manifest |
| Unbounded rings | Surprise bill, rate limits | Token and time budget per run |
| Prompt injection from file contents | Model writes what an attacker wants | Delimit content, allowlist writable paths, sandbox runs |
| Snapshot false confidence | Users think they can revert anything | Document the gap, then move to worktrees |
| Secrets in logs | Private code leaves the machine | Ignore list, redaction, `doctor --leaks` |
| One maintainer | Bus factor of one | Small package, no dependencies, written docs |
| Duplicate trees | Confusion about the real source | `molt/` is the only maintained tree; staging is read-only |

## Decisions, so they are not relitigated

- Standard library only. No `requests`, `rich` or `textual`.
- The newest file is not automatically the best file.
- Persona goes on the generation pass only. The judge stays neutral.
- Snapshots default to dry-run and never delete.
- `molt_staging/` and its zip stay untouched.
- Work that removes files needs an explicit instruction, not an inference.
