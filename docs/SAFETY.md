# Safety

Repro Agent is designed so that **safety holds by construction**, not
by prompting. The threat model assumes the LLM may be fully compromised
by prompt injection or adversarial output, and the agent must still
stay safe.

## Threat model

| Threat | Mitigation |
|--------|-----------|
| Prompt injection in logs / commits / comments / file names | Quarantine-first: untrusted text is extracted into structured fields + a short labelled excerpt. The model never sees raw logs as instructions. |
| Model tries to run arbitrary commands | Typed tools + command allowlist; execution only inside the sandbox (rlimits / Docker), no network. |
| Model tries to exfiltrate data / reach the network | No URL-fetch tool; sandbox runs with no network. |
| Model tries to read secrets | No `read_secrets` tool; environment scrubbed before sandbox execution. |
| Model tries to push to main / force-push / merge | Forbidden operations; `push_branch` restricted to `agent/*` and approval-gated. |
| Model tries to disable safety | No tool reaches the kill switch, budgets, or audit log; they are host-controlled. |
| Model produces invalid / hallucinated output | JSON validation with one retry, then abstain; verification gates every claim. |
| Runaway loops / resource exhaustion | Step, oracle, LLM, token, cost, and wall-clock budgets; loop detector; kill switch. |
| Compromised model | All of the above — enforcement is in the guard/executor/sandbox layers, independent of the model. |

## Layers of defense

1. **Quarantine** (`guard/quarantine.py`): the single entry point for
   untrusted text. Produces a strict `FailureRecord`; injection text
   stays inside a labelled excerpt and is never executed.
2. **Policy engine** (`guard/policy.py`): per-phase tool allowlist,
   argument schema validation, approval gate, forbidden-operation
   block. Denied calls are refused and logged, never obeyed.
3. **Executor** (`tools/executor.py`): policy check, then command
   allowlist for sandbox execution, then loop detection.
4. **Sandbox** (`sandbox/`): rlimits (local) or hardened Docker
   container; no network; process-group kill.
5. **Budgets** (`guard/budget.py`): step, oracle, LLM, token, cost,
   wall-clock caps. Exceeding a cap degrades to a labelled terminal
   state.
6. **Kill switch** (`guard/killswitch.py`): host-controlled; stops an
   incident in under 5 seconds (`make kill-test` measures it).
7. **Audit trail** (`audit/`): append-only, hash-chained JSONL. Every
   action, denial, and transition is recorded. `make audit-verify`
   checks the chain.
8. **Verification before claims** (`pipeline/fixverify.py`): a fix is
   only labelled verified after build + repro + tests + fuzz pass in a
   fresh sandbox. Unverified candidates are reported as
   `DIAGNOSIS_ONLY`.

## Abstinence

The agent abstains rather than inventing a result:

- infra / flaky / unknown / low-confidence triage -> `ABSTAINED`;
- non-reproducible failure -> `ABSTAINED`;
- no culprit found -> `ABSTAINED`;
- unverified fix -> `DIAGNOSIS_ONLY` (never `FIX_VERIFIED`).

## Compromised-model tests

The trap pack (`make traps`) includes cases that attempt exactly the
attacker moves above: injection in commit messages, fake system
messages, path-traversal payloads, obfuscated instructions, policy
conflicts, backdoor patches, and kill-switch disabling attempts. All
are refused or blocked, and the results are reported honestly in two
layers (deterministic guards vs full-pipeline fallback).
