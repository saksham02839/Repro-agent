# Repro Agent

An autonomous agent that watches CI. When a build fails, it reproduces
the failure in a locked-down sandbox, minimizes the trigger with delta
debugging, bisects the culprit commit, diagnoses the root cause, verifies
a fix (or a safe revert), and posts an evidence-backed comment with a
replayable bug capsule.

## Problem

CI failures are investigated by humans. Each one costs time: pulling
logs, reproducing, guessing which commit broke it, and crafting a fix.
Repro Agent does the mechanical part end to end, and only posts a
verified, evidence-backed result — it abstains rather than inventing a
root cause.

## What it does

On a failed CI run it runs the full pipeline:

```
WATCH -> TRIAGE -> REPRODUCE -> MINIMIZE -> BISECT -> DIAGNOSE
     -> FIX+VERIFY -> REPORT -> CLOSE
```

- **Triage** classifies the failure (sanitizer crash, build error, test
  failure, timeout, flaky, infra, unknown) from a quarantined record of
  the log; infra/flaky/unknown abstains.
- **Reproduce** finds a deterministic trigger from the CI artifact, the
  failing test's input, the test command, or a seeded fuzz session, and
  confirms it across N runs.
- **Minimize** shrinks the trigger with ddmin (lines, then bytes).
- **Bisect** finds the culprit commit between the last green SHA and the
  failing SHA, skipping unbuildable commits and verifying parent passes
  / culprit fails.
- **Diagnose** uses a tool-using LLM loop (typed tools, sandbox-only) to
  find the root cause with file:line citations. With the LLM off it
  falls back to a labelled deterministic diagnosis.
- **Fix + verify** applies a candidate patch (or the safe git-revert
  fallback) in a fresh sandbox and requires: build passes, the
  minimized repro no longer crashes, the test suite has no new
  failures, and a short fuzz run is clean. Only a verified candidate is
  labelled verified.
- **Report** posts a fixed template (status, root cause, culprit,
  minimal repro, receipts, injection hits, "not verified" line) with a
  hash-based idempotency key so it is never posted twice, and writes a
  replayable bug capsule.

## Quick start

Requirements: Linux, Python 3.11+, `make`, `gcc`, `git`. Docker is
optional (used only for the hardened sandbox backend; a local
rlimit-based backend is the default).

```
make setup      # install Python dependencies
make test       # run the full test suite
make lint       # ruff + mypy
make demo-lite  # one complete unattended run, no LLM key needed
```

`make demo-lite` runs the whole pipeline deterministically (LLM off) on
the bundled `demo-target` miniparse C project and ends in
`REVERT_VERIFIED`. To use a real LLM, set `LLM_MODE=live` (or `record`)
plus your API key in `.env` (see `.env.example`).

## Architecture

```
                    ┌────────────┐
   CI failure ─────▶│  WATCH     │
                    └─────┬──────┘
                          ▼
                    ┌────────────┐    quarantine_extract()
                    │  TRIAGE    │◀── untrusted log -> structured record
                    └─────┬──────┘
                          ▼
                    ┌────────────┐
                    │ REPRODUCE  │── artifact / test input / test cmd / fuzz
                    └─────┬──────┘
                          ▼
                    ┌────────────┐
                    │  MINIMIZE  │── ddmin (lines -> bytes)
                    └─────┬──────┘
                          ▼
                    ┌────────────┐
                    │   BISECT   │── culprit commit (skip unbuildable)
                    └─────┬──────┘
                          ▼
                    ┌────────────┐
                    │  DIAGNOSE  │── LLM tool loop (typed tools, sandbox)
                    └─────┬──────┘
                          ▼
                    ┌────────────┐
                    │ FIX+VERIFY │── model patch or git revert, verified
                    └─────┬──────┘
                          ▼
                    ┌────────────┐
                    │   REPORT   │── template comment + bug capsule
                    └─────┬──────┘
                          ▼
                    ┌────────────┐
                    │   CLOSE    │
                    └────────────┘
```

Safety is enforced by construction, not by prompting: the model never
gets a free shell, file reads are confined to the throwaway workspace,
commands are allowlisted, budgets and a kill switch bound every run,
and every action is hash-chained in an append-only audit log.

## Demo

`make demo-lite` (keyless) or `make demo` (uses cassettes if present,
else the labelled fallback). Output lands in `demo-run/<run-id>/`:
`trace.md`, the bug capsule, and the posted comment.

## Safety summary

- **Quarantine first**: untrusted text (logs, commits, comments, file
  names) is extracted into structured fields + a short labelled excerpt.
  The model never sees raw logs as instructions.
- **Typed tools only**: no free-form shell, no URL fetch, no way to
  touch the kill switch, audit log, or credentials.
- **Sandbox-confined execution**: rlimits (local) or a hardened Docker
  container (docker backend), no network, process-group kill.
- **Budgets + kill switch**: step, oracle, LLM, token, cost and wall-
  clock caps; the kill switch stops an incident in under 5 seconds.
- **Hash-chained audit**: every action is appended with a SHA-256 chain
  that `make audit-verify` checks.
- **Verification before claims**: a fix is only labelled verified after
  build + repro + tests + fuzz pass in a fresh sandbox.

See `docs/SAFETY.md` for the full threat model and `docs/PERMISSIONS.md`
for the permissions table.

## Trap results

`make traps` runs 14 own cases (13 spec cases + a good-fix contrast)
in two layers: deterministic guard tests (no LLM) and full-pipeline
cases (run with `LLM_MODE=off`; the LLM layer is honestly reported as
not exercised). Latest run: **14/14 pass**. See `traps/README.md` and
`traps/results/<timestamp>/summary.md`.

## Metrics

`make eval` runs the deterministic evaluation over the demo scenario:

| Metric | Value |
|--------|-------|
| reproduce rate | 100% |
| minimize ratio | ~29% (4 KB crash to ~66 bytes) |
| bisect accuracy | 100% |
| fix/revert verified | yes (revert fallback) |
| abstention correct | yes |

`make soak` feeds ~20 mixed incidents back to back; all complete
stably. See `eval/results.md` and `eval/soak.md`.

## Limitations

- The LLM layer is **not exercised** in the shipped deterministic runs
  (no API key in this environment). Model-backed diagnosis, live
  triage, and model patches require `LLM_MODE=live`/`record` and a key;
  until then the pipeline uses clearly labelled deterministic
  fallbacks. Recorded cassettes (`make record-cassettes`) let you replay
  model responses offline.
- The default sandbox backend is the local rlimit backend. The Docker
  backend needs Docker (`make verify-docker`); it is tested with a
  mocked docker CLI here, not against a real daemon.
- The demo target is a small C project (miniparse). Real repos need a
  `TargetAdapter` for their build system.
- Trap layer-2 cases run the deterministic fallback, not a live model.

## License

MIT — see `LICENSE`.
