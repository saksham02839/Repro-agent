# PROGRESS — Repro Agent

Status: in progress (see checklist below). This file is the resume point: if the
session is cut, read this, then carry on from "Next action".

## Phase checklist

| Phase | Description | Status |
|-------|-------------|--------|
| 0 | Env probe, plan, skeleton, LICENSE, Makefile, CI, PROGRESS, ASSUMPTIONS, ENVIRONMENT | [x] |
| 1 | Core primitives: config, models, store, audit, redaction, budgets, killswitch, policy | [x] |
| 2 | Sandbox backends, C adapter, demo-target + history, LocalForge + CI runner | [ ] |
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

Phase 2: sandbox backends (local + docker with mocked-CLI unit tests), C/C++ adapter,
demo-target miniparse project + scripts/make_history.sh, LocalForge + local CI runner.

## Phase 1 gate (passed)

- Unit tests: 18 passed (store, audit hash chain + tamper detection, redaction,
  budgets, kill switch, policy engine, idempotency keys, serialisation).
- ruff clean; mypy clean (20 source files).
