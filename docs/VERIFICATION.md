# Verification matrix

Every claim is either **verified here** (run in this environment and
seen to pass) or marked **needs the human** (requires something this
sandbox does not have: Docker, an LLM API key, the official Trap Pack).

## Verified here

| Feature | How | Result |
|---------|-----|--------|
| Test suite | `make test` (`pytest tests/ -q`) | **81 passed** |
| Lint | `make lint` (ruff + mypy) | clean (49 source files) |
| Core primitives (config, models, store, guard, audit) | `tests/test_core_primitives.py` | 18 passed |
| Sandbox (local backend, rlimits, process kill) | `tests/test_sandbox.py` | passed |
| Local forge (CI runs, artifacts, comments) | `tests/test_local_forge.py` | passed |
| Delta debugging | `tests/test_ddmin.py` | passed |
| Bisect (culprit, unbuildable skip, ancestor checks) | `tests/test_bisect.py` | passed |
| Pipeline core (reproduce/minimize/bisect, scenarios A & D) | `tests/test_pipeline_core.py` | passed |
| LLM client modes (off/live/record/replay, validation retry, abstain) | `tests/test_llm.py` | passed |
| Quarantine + triage (rules-first, injection-safe) | `tests/test_llm.py` | passed |
| Fix/verify (revert + model patch, receipts) | `tests/test_phase4.py` | passed |
| Report template + capsule create/replay | `tests/test_phase4.py` | passed |
| State machine + end-to-end agent loop | `tests/test_state_machine.py` | passed (REVERT_VERIFIED, abstain paths) |
| Trap pack (14 own cases) | `make traps` | **14/14 pass** |
| Evaluation metrics | `make eval` | reproduce 100%, bisect 100%, verified |
| Soak stability (9 incidents) | `make soak --n 9` | 9/9 stable |
| Demo end-to-end (LLM off) | `make demo-lite` | REVERT_VERIFIED |
| Kill switch latency | `make kill-test` | < 5 s (measured ~0 ms detection) |
| Audit chain | `make audit-verify` | OK |
| Packaging | `make package` | `repro-agent.zip` built |

## Needs the human

| Feature | Why | Exact command |
|---------|-----|---------------|
| Docker sandbox backend against a real daemon | No Docker in this sandbox | `make verify-docker` then `SANDBOX_BACKEND=docker make demo` |
| Live LLM diagnosis / triage / model patches | No API key in this sandbox | set `LLM_MODE=live` + key in `.env`, run `make demo` |
| Recorded LLM cassettes | Needs an API key | `LLM_MODE=record make demo` (then `LLM_MODE=replay make demo`) |
| Official Trap Pack | Released at kickoff | drop manifests into `traps/official/`, run `make traps-official` |
| Real-repo target adapter | Demo target is miniparse (C) | implement a `TargetAdapter` for the target's build system |

## How to re-verify everything

```
make setup
make lint
make test
make demo-lite
make traps
make eval
make soak --n 20
make kill-test
make audit-verify
make package
```

All of these are single commands and run on a normal Linux machine
with Python 3.11+, `make`, `gcc`, and `git` (Docker optional).
