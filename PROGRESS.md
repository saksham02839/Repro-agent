# PROGRESS — Repro Agent

Status: in progress (see checklist below). This file is the resume point: if the
session is cut, read this, then carry on from "Next action".

## Phase checklist

| Phase | Description | Status |
|-------|-------------|--------|
| 0 | Env probe, plan, skeleton, LICENSE, Makefile, CI, PROGRESS, ASSUMPTIONS, ENVIRONMENT | [x] |
| 1 | Core primitives: config, models, store, audit, redaction, budgets, killswitch, policy | [x] |
| 2 | Sandbox backends, C adapter, demo-target + history, LocalForge + CI runner | [x] |
| 3 | Deterministic core: reproduce, signature, mini fuzzer, ddmin, bisect | [ ] |
| 4 | LLM layer, quarantine, triage, diagnose loop, fix/verify, report, capsule | [ ] |
| 5 | Safety: injection scanner, taint, approvals, compromised-model suite | [ ] |
| 6 | Orchestrator daemon: queue, resume, idempotency, watchdog, health, soak | [ ] |
| 7 | GitHubForge, pytest adapter, scenarios B/C | [ ] |
| 8 | Monitoring dashboard, CLI polish, kill-test | [ ] |
| 9 | Trap harness, 13 own cases, ingestion adapter, official slot, committed results | [ ] |
| 10 | Eval harness, traces, docs, demo script, VERIFICATION, package zip | [ ] |

## Current state

- Environment probed (docs/ENVIRONMENT.md). No Docker/clang/cmake locally: the Docker
  backend is unit-tested against a mocked docker CLI, `make verify-docker` is provided
  for the human, and all local verification uses the local sandbox backend with gcc
  ASan/UBSan/TSan.
- Python deps installed via pip: pydantic, pydantic-settings, fastapi, uvicorn, httpx,
  pytest, ruff, mypy. Versions pinned in requirements.lock.

## Known issues

- None so far.

## Next action

Phase 3: deterministic core — reproduce (N runs, artifact/test-input/fuzz sources),
signature matching, mini fuzzer, ddmin (with 1-minimality unit tests), bisect with
unbuildable-skip.

## Phase 2 gate (passed)

- Local sandbox backend runs for real (timeouts, process-group kill, scrubbed env).
- Docker backend unit-tested against a mocked docker CLI (hardening flags asserted).
- CppAdapter signature extraction verified against real ASan/UBSan/TSan output shapes.
- demo-target miniparse: verified locally — `make test` passes on the safe commits,
  `make fuzz-smoke` crashes with ASan heap-buffer-overflow on the culprit and saves a
  crash artifact; unbuildable commits classified correctly; infra/flaky simulations
  record the right run statuses.
- make_history.sh: 32 deterministic commits, culprit + 4 scenario refs.
- 38 tests green; ruff + mypy clean.

## Phase 1 gate (passed)

- Unit tests: 18 passed (store, audit hash chain + tamper detection, redaction,
  budgets, kill switch, policy engine, idempotency keys, serialisation).
- ruff clean; mypy clean (20 source files).
