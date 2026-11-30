# Architecture

Repro Agent is a state-machine-driven pipeline. Every phase is
explicit, checkpointed, and audited. The design goal: **safety by
construction** — the agent stays safe even if the LLM is fully
compromised by prompt injection (see `SAFETY.md`).

## Pipeline

```
WATCH -> TRIAGE -> REPRODUCE -> MINIMIZE -> BISECT -> DIAGNOSE
     -> FIX+VERIFY -> REPORT -> CLOSE
```

Transitions are an explicit whitelist (`pipeline/state_machine.py`);
skipping a step is illegal. Any phase can jump to `CLOSE` with a
terminal status: `FIX_VERIFIED`, `REVERT_VERIFIED`, `DIAGNOSIS_ONLY`,
`ABSTAINED`, `KILLED`, `FAILED`.

## Components

| Module | Responsibility |
|--------|----------------|
| `config.py` | Environment-driven settings (LLM mode, budgets, sandbox backend). |
| `models.py` | Domain models: `Incident`, `CrashSignature`, `Receipt`, `CapsuleManifest`, statuses, `PipelineState`. |
| `store.py` | SQLite incident store, queue, approvals, checkpoints. |
| `guard/` | `redact` (secret scrubbing), `budget` (caps), `killswitch`, `policy` (per-phase allowlist), `quarantine` (untrusted text -> structured record). |
| `audit/` | `log` (append-only hash-chained JSONL), `verify` (chain check), `trace_export` (human-readable trace.md). |
| `tools/` | `registry` (typed tool specs), `executor` (policy-enforced execution). |
| `sandbox/` | `base` (interface), `limits` (rlimits), `local_backend` (rlimit sandbox), `docker_backend` (hardened container), `Dockerfile`. |
| `targets/` | `base` (adapter interface), `cpp` (C/C++: make detection, ASan/UBSan flags, signature extraction). |
| `forge/` | `base` (CI interface), `local_forge` (bare repo + CI runner + runs/comments). |
| `pipeline/` | `fuzz`, `ddmin`, `reproduce`, `bisect`, `triage`, `diagnose`, `fixverify`, `report`, `capsule`, `state_machine`. |
| `llm/` | `roles`, `cassette`, `providers`, `client` (live/record/replay/off, validation retry). |
| `traps/` | Trap pack runner + case setup. |
| `eval/` | Evaluation + soak harness. |
| `packaging.py` | `repro-agent.zip` builder. |
| `cli.py` | Command-line entry point. |

## Data flow for one incident

1. **WATCH**: an event (failed CI run) starts an `Incident` in the
   store with a stable `run_id`.
2. **TRIAGE**: the raw log is size-capped and passed to
   `quarantine_extract`, producing a `FailureRecord` (error type,
   frames, file paths, test names, sanitizer, labelled excerpt). Rules
   classify first; the LLM is used only when ambiguous. Infra/flaky/
   unknown/low-confidence abstains.
3. **REPRODUCE**: the forge's run record provides artifacts + logs.
   `Reproducer` tries input sources in order (CI artifact -> failing
   test input -> test command -> seeded fuzz) and confirms the crash
   signature across N runs.
4. **MINIMIZE**: `ddmin_lines` then `ddmin_bytes` shrink the trigger,
   charged against the oracle budget.
5. **BISECT**: `bisect` binary-searches `(last_green, failing]`,
   skipping unbuildable commits, then verifies culprit-fails /
   parent-passes in fresh workspaces.
6. **DIAGNOSE**: a tool-using LLM loop (typed tools, sandbox-only)
   investigates; output is JSON-validated (one retry, then abstain).
   LLM off -> labelled deterministic fallback.
7. **FIX+VERIFY**: the model patch (then the git-revert fallback) is
   applied in a fresh workspace and must pass build + repro + tests +
   short fuzz. Receipts are recorded.
8. **REPORT**: the fixed template is filled from structured fields, a
   capsule is written, and the comment is posted idempotently.
9. **CLOSE**: the incident is finalised; `trace.md` is exported.

## Reproducibility

- The demo history (`demo-target/scripts/make_history.sh`) is 32
  deterministic commits with a tagged culprit.
- The local sandbox uses `prlimit` for rlimits (fork-safe) and kills
  process groups.
- The Docker backend runs a hardened container (no privileges, no
  network by default, read-only root where possible).
- Cassettes make LLM runs reproducible offline (`LLM_MODE=replay`).

## Module dependency direction

`cli -> pipeline/state_machine -> (pipeline phases, guard, llm, tools,
sandbox, targets, forge, audit, store)`. No phase imports the CLI.
The LLM client depends on the guard layer (budget, kill switch, audit)
so every call is charged and audited regardless of mode.
