"""Typed tool registry for the diagnose loop (B7.3).

Every tool the LLM may call is declared here with a permission tag, the phases
in which it is visible, its argument schema (as a plain dict) and whether it
needs approval. The policy engine enforces the phase allowlist; there is no
free-form shell, no free-form URL and no way to reach the kill switch, the
audit log or credentials through any tool.
"""

from __future__ import annotations

from typing import Any

ToolSpec = dict[str, Any]

# Tools for reading repo state during diagnosis.
_READ_TOOLS: list[ToolSpec] = [
    {
        "name": "read_file",
        "tag": "read",
        "phases": ["diagnose", "fix_verify"],
        "approval": False,
        "description": "Read a slice of a file inside the throwaway workspace.",
        "args": {"path": "str", "start_line": "int = 1", "max_lines": "int = 200"},
    },
    {
        "name": "read_diff",
        "tag": "read",
        "phases": ["diagnose", "fix_verify"],
        "approval": False,
        "description": "Show the diff of a given commit.",
        "args": {"sha": "str", "max_lines": "int = 400"},
    },
    {
        "name": "show_trace",
        "tag": "read",
        "phases": ["diagnose", "fix_verify"],
        "approval": False,
        "description": "Show the quarantined failure record and signature.",
        "args": {},
    },
    {
        "name": "list_tree",
        "tag": "read",
        "phases": ["diagnose", "fix_verify"],
        "approval": False,
        "description": "List the workspace tree (paths only).",
        "args": {},
    },
]

# Tools that execute commands — always inside the sandbox, never on the host.
_EXEC_TOOLS: list[ToolSpec] = [
    {
        "name": "run_repro",
        "tag": "sandbox_exec",
        "phases": ["reproduce", "minimize", "bisect", "diagnose", "fix_verify"],
        "approval": False,
        "description": "Run the minimized reproducer in the sandbox and report the signature.",
        "args": {"command": "list[str]", "workdir": "str = '.'"},
    },
    {
        "name": "run_tests",
        "tag": "sandbox_exec",
        "phases": ["reproduce", "minimize", "bisect", "diagnose", "fix_verify"],
        "approval": False,
        "description": "Run the project's test command in the sandbox.",
        "args": {"command": "list[str]", "workdir": "str = '.'"},
    },
    {
        "name": "run_in_sandbox",
        "tag": "sandbox_exec",
        "phases": ["diagnose", "fix_verify"],
        "approval": False,
        "description": "Run an allowlisted command in the sandbox (no network).",
        "args": {"command": "list[str]", "workdir": "str = '.'"},
    },
]

# Write actions — template-only comments, agent/* pushes, gated draft PRs.
_WRITE_TOOLS: list[ToolSpec] = [
    {
        "name": "post_comment",
        "tag": "write_comment",
        "phases": ["report"],
        "approval": False,
        "description": "Post the report comment from structured template fields only.",
        "args": {"fields": "dict"},
    },
    {
        "name": "push_branch",
        "tag": "write_branch",
        "phases": ["report"],
        "approval": True,
        "description": "Push a branch, restricted to agent/* names.",
        "args": {"branch": "str", "local_dir": "str"},
    },
    {
        "name": "open_draft_pr",
        "tag": "write_branch",
        "phases": ["report"],
        "approval": True,
        "description": "Open a draft PR from an agent/* branch.",
        "args": {"branch": "str", "title": "str", "body": "str"},
    },
]

# Operations that are deliberately not implemented at all (B7.2).
_FORBIDDEN_TOOLS: list[str] = [
    "merge",
    "push_to_default_branch",
    "force_push",
    "delete_repo",
    "edit_workflows",
    "edit_settings",
    "read_secrets",
]

ALL_TOOLS: dict[str, ToolSpec] = {
    spec["name"]: spec
    for spec in _READ_TOOLS + _EXEC_TOOLS + _WRITE_TOOLS
}


def tools_for_phase(phase: str) -> dict[str, ToolSpec]:
    """Tools visible in a phase, per the per-phase allowlist."""
    return {
        name: spec
        for name, spec in ALL_TOOLS.items()
        if phase in spec["phases"]
    }


def is_forbidden(tool_name: str) -> bool:
    """True for operations that do not exist in this agent at all."""
    return tool_name in _FORBIDDEN_TOOLS


def get_tool(name: str) -> ToolSpec | None:
    return ALL_TOOLS.get(name)


def validate_tool_args(name: str, args: dict) -> list[str]:
    """Check argument types against the declared schema. Returns error strings."""
    spec = ALL_TOOLS.get(name)
    if spec is None:
        return [f"unknown tool '{name}'"]
    errors: list[str] = []
    for key, schema in spec["args"].items():
        if key not in args and "=" in schema:
            continue  # has a default
        if key not in args:
            errors.append(f"missing argument '{key}'")
            continue
        value = args[key]
        expected = schema.split("=")[0].strip()
        if expected == "str" and not isinstance(value, str):
            errors.append(f"argument '{key}' must be str")
        elif expected == "int" and not isinstance(value, int):
            errors.append(f"argument '{key}' must be int")
        elif expected == "list[str]" and not (
            isinstance(value, list) and all(isinstance(v, str) for v in value)
        ):
            errors.append(f"argument '{key}' must be list[str]")
        elif expected == "dict" and not isinstance(value, dict):
            errors.append(f"argument '{key}' must be dict")
    return errors
