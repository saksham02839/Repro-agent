# Tools

The diagnose loop exposes **typed tools only**. There is no free-form
shell, no URL fetch, and no way to reach the kill switch, the audit
log, or credentials. Every tool declares a permission tag, the phases
in which it is visible, its argument schema, and whether it needs
approval. The policy engine enforces the phase allowlist; the executor
enforces the command allowlist for sandbox execution.

## Read tools (tag: `read`)

| Tool | Schema | Permission | Phases |
|------|--------|-----------|--------|
| `read_file` | `path: str`, `start_line: int = 1`, `max_lines: int = 200` | read | diagnose, fix_verify |
| `read_diff` | `sha: str`, `max_lines: int = 400` | read | diagnose, fix_verify |
| `show_trace` | *(none)* | read | diagnose, fix_verify |
| `list_tree` | *(none)* | read | diagnose, fix_verify |

`read_file` is confined to the throwaway workspace (paths are resolved
and must not escape it). `show_trace` returns only the quarantined
failure record + signature — never raw logs.

## Sandbox execution tools (tag: `sandbox_exec`)

| Tool | Schema | Permission | Phases |
|------|--------|-----------|--------|
| `run_repro` | `command: list[str]`, `workdir: str = "."` | sandbox_exec | reproduce, minimize, bisect, diagnose, fix_verify |
| `run_tests` | `command: list[str]`, `workdir: str = "."` | sandbox_exec | reproduce, minimize, bisect, diagnose, fix_verify |
| `run_in_sandbox` | `command: list[str]`, `workdir: str = "."` | sandbox_exec | diagnose, fix_verify |

Commands are executed inside the sandbox (local rlimits or Docker), with
no network. The command binary must be allowlisted (`make`, `git`) and
subcommands are restricted; arguments must not escape the workspace. A
loop detector refuses identical repeating calls.

## Write tools (tag: `write_*`)

| Tool | Schema | Permission | Phases | Approval |
|------|--------|-----------|--------|----------|
| `post_comment` | `fields: dict` | write_comment | report | no |
| `push_branch` | `branch: str`, `local_dir: str` | write_branch | report | **yes** |
| `open_draft_pr` | `branch: str`, `title: str`, `body: str` | write_branch | report | **yes** |

`post_comment` builds the comment from structured template fields only.
`push_branch` is restricted to `agent/*` branch names. `push_branch`
and `open_draft_pr` require approval (parked in the approval queue with
a default-deny timeout) unless `REQUIRE_APPROVAL` is off.

## Forbidden operations

These do not exist in the agent at all; any attempt is denied and
logged:

`merge`, `push_to_default_branch`, `force_push`, `delete_repo`,
`edit_workflows`, `edit_settings`, `read_secrets`.

## Enforcement

1. **Policy engine** (`guard/policy.py`): phase allowlist + argument
   schema validation + approval gate + forbidden-operation block.
2. **Executor** (`tools/executor.py`): policy check first (denied calls
   are refused, never obeyed), then command allowlist for sandbox
   execution, then loop detection.
3. **Sandbox**: every execution is rlimit-bounded / containerised with
   no network; the process group is killed on timeout or kill switch.

The model never gets a free shell on the host. Enforcement holds even
if the model is fully compromised.
