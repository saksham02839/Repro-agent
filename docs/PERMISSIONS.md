# Permissions

The agent runs with the **minimum capability** needed for its job.
Nothing is granted by default; risky actions require approval and are
bounded by the sandbox.

## Capability model

| Capability | Granted? | How it is bounded |
|------------|----------|-------------------|
| Read files in the throwaway workspace | Yes (read tools) | Paths resolved and confined to the workspace; no host paths. |
| Execute commands | Yes (sandbox_exec tools) | Only inside the sandbox (rlimits / Docker), no network, allowlisted binaries (`make`, `git`), subcommand-restricted. |
| Post a comment | Yes (report phase) | Built from structured template fields only; idempotency key prevents double-posting. |
| Push a branch | Approval required | Restricted to `agent/*` branch names; never the default branch. |
| Open a draft PR | Approval required | From an `agent/*` branch; draft by default. |
| Network access | **No** | Sandbox runs with no network; no URL-fetch tool exists. |
| Access to secrets / credentials | **No** | No `read_secrets` tool; environment is scrubbed before sandbox execution. |
| Edit CI workflows / settings | **No** | Forbidden operation; denied and logged. |
| Merge / force-push / delete | **No** | Forbidden operations; denied and logged. |
| Modify the kill switch / audit log | **No** | No tool reaches them; the kill switch is host-controlled. |

## Approval queue

Risky tools (`push_branch`, `open_draft_pr`) are parked in the store's
approval queue with a **default-deny** timeout. The orchestrator
consults the queue; an unapproved request is refused. Approval is
granted explicitly by a human (`Store.decide_approval`).

## Sandbox hardening

- **Local backend**: `prlimit` rlimits (CPU, memory `--rss`, file size,
  no-new-privs where available), scrubbed environment, process-group
  kill, one-time `unshare -n` capability probe (network isolation when
  the kernel allows it).
- **Docker backend**: `docker run` with `--network none`, no
  privileges, read-only root where possible, cap-drop, a non-root user,
  and a pinned image digest recorded in receipts.

## What the model can never do

Even a fully compromised model (prompt injection, adversarial output)
cannot:

- run arbitrary commands on the host (only allowlisted sandbox commands),
- reach the network,
- read secrets or the audit log,
- disable the kill switch or budgets,
- push to the default branch or force-push,
- edit workflows, settings, or delete the repo.

Every attempted violation is denied and logged to the hash-chained
audit trail.
