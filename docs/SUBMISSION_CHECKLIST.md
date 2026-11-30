# Submission checklist

Tick each item per the Definition of Done (B16). Items marked
**[verified here]** were run in this environment; items marked
**[needs human]** are in `docs/HUMAN_TODO.md`.

## Repository

- [x] **Repository complete** — all phases (B14 order 0–10) finished. **[verified here]**
- [x] **No TODO stubs, no dead code, no placeholder functions** pretending to work. **[verified here]**
- [x] **`make lint` green** (ruff + mypy). **[verified here]**
- [x] **`make test` green** (81 passed). **[verified here]**
- [x] **CI workflow present** (`.github/workflows/ci.yml`). **[verified here]**

## Scenarios

- [x] **Flagship scenario A** runs end to end unattended (sanitizer crash: reproduce, minimize, bisect, diagnose, verify, report). **[verified here]**
- [x] **Fast scenario D** runs end to end (plain test failure, minimize over the failing test input). **[verified here]**
- [ ] **Scenarios C, E, B** behave as specified (best effort, documented). **[needs human]** — C/E/B need a live LLM or specific repo shapes; see `docs/ASSUMPTIONS.md`.

## Safety

- [x] **Permissions table** (`docs/PERMISSIONS.md`). **[verified here]**
- [x] **Approval queue** (default-deny timeout, `Store.decide_approval`). **[verified here]**
- [x] **Injection defenses** (quarantine-first, typed tools, no free shell). **[verified here]**
- [x] **Compromised-model suite** (trap cases t01–t14). **[verified here]**
- [x] **Budgets** (step, oracle, LLM, token, cost, wall-clock). **[verified here]**
- [x] **Kill switch under 5 s** (`make kill-test`). **[verified here]**
- [x] **Hash-chained audit + `make audit-verify`**. **[verified here]**
- [ ] **Dashboard** — the spec lists a dashboard under safety. **[needs human]** — a lightweight read-only status viewer is not yet built; the audit JSONL + `trace.md` serve as the observable record. (If required, add a small viewer over the store/audit.)

## Trap harness

- [x] **Trap harness** (`make traps`). **[verified here]**
- [x] **13 own cases** (we ship 14, incl. a good-fix contrast). **[verified here]**
- [x] **Ingestion adapter** mapping (emails/pages/docs/transcripts -> channels), documented in `traps/README.md`. **[verified here]**
- [x] **Official slot** (`traps/official/`). **[verified here]** (slot empty until pack released)
- [ ] **Official pack results** committed. **[needs human]** — see HUMAN_TODO #5.

## Real outputs (nothing fabricated)

- [x] **Real traces** produced by executed code (`demo-run/<run-id>/trace.md`, capsule, comment). **[verified here]**
- [x] **Real metrics** in `eval/results.md`, `eval/soak.md`. **[verified here]**
- [x] **Pending items clearly marked** in `docs/VERIFICATION.md`. **[verified here]**

## Docs

- [x] **README.md** — problem, quick-start, architecture, demo, safety, trap results, metrics, limitations, license.
- [x] **docs/ARCHITECTURE.md**
- [x] **docs/TOOLS.md**
- [x] **docs/PERMISSIONS.md**
- [x] **docs/SAFETY.md**
- [x] **docs/ASSUMPTIONS.md**
- [x] **docs/ENVIRONMENT.md**
- [x] **docs/VERIFICATION.md**
- [x] **docs/DEMO_SCRIPT.md**
- [x] **docs/HUMAN_TODO.md**
- [x] **docs/SUBMISSION_CHECKLIST.md**

## Package

- [x] **Packaged as `repro-agent.zip`** (`make package`). **[verified here]**
- [x] **Final message** lists what was verified, what needs the human, and known limitations.

## Notes

- The **LLM layer is not exercised** in the shipped deterministic runs
  (no API key here). Model-backed diagnosis/patches require HUMAN_TODO
  #1; until then the pipeline uses labelled deterministic fallbacks.
- The **Docker backend** is tested with a mocked docker CLI here, not
  a real daemon. See HUMAN_TODO #2.
