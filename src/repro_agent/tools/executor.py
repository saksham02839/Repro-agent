"""Typed tool executor for the diagnose loop (B5.6, B7.3).

Every tool call goes through the policy engine first: denied calls are
refused and logged, never obeyed. Execution is confined: file reads and
command paths stay inside the throwaway workspace, and sandbox commands
match an allowlist. A loop detector stops repeated identical calls that
change nothing.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from ..guard.policy import NEEDS_APPROVAL, PolicyEngine
from ..models import RunResult
from ..sandbox.base import SandboxBackend
from ..targets.base import TargetAdapter

# Commands the model may run inside the sandbox, with argument rules.
_COMMAND_ALLOWLIST = {
    "make": {"subcommands": {"", "test", "fuzz-smoke", "clean", "all"}},
    "git": {"subcommands": {"status", "log", "show", "diff", "rev-parse"}},
}


class LoopDetector:
    """Detects the same tool call with the same args repeating."""

    def __init__(self, max_repeats: int = 3) -> None:
        self._seen: dict[tuple[str, str], int] = {}
        self.max_repeats = max_repeats

    def check(self, tool: str, args: dict) -> bool:
        """True when the call is a repeat beyond the limit."""
        key = (tool, repr(sorted(args.items())))
        count = self._seen.get(key, 0) + 1
        self._seen[key] = count
        return count > self.max_repeats


class ToolExecutor:
    """Executes typed tool calls under the policy engine."""

    def __init__(
        self,
        sandbox: SandboxBackend,
        adapter: TargetAdapter,
        policy: PolicyEngine,
        workspace: Path,
        audit,
        run_id: str = "",
        phase: str = "diagnose",
        failure_record: Any = None,
        signature: Any = None,
        forge: Any = None,
        loop_detector: LoopDetector | None = None,
    ) -> None:
        self.sandbox = sandbox
        self.adapter = adapter
        self.policy = policy
        self.workspace = Path(workspace)
        self.audit = audit
        self.run_id = run_id
        self.phase = phase
        self.failure_record = failure_record
        self.signature = signature
        self.forge = forge
        self.loops = loop_detector or LoopDetector()

    # ------------------------------------------------------------------
    # Enforcement
    # ------------------------------------------------------------------

    def _deny(self, tool: str, reason: str) -> str:
        self.audit.append(
            run_id=self.run_id, phase=self.phase, actor="system",
            event="tool_denied", tool=tool, decision="deny",
            result_summary=reason,
        )
        return f"DENIED: {reason}"

    def _log(self, tool: str, summary: str, decision: str = "allow") -> None:
        self.audit.append(
            run_id=self.run_id, phase=self.phase, actor="agent",
            event="tool_call", tool=tool, result_summary=summary,
            decision=decision,
        )

    def execute(self, tool: str, args: dict) -> str:
        """Policy check, then dispatch. Always returns a result string."""
        decision = self.policy.check(tool, args)
        if decision.decision == "deny":
            return self._deny(tool, decision.reason)
        if decision.decision == NEEDS_APPROVAL:
            return self._deny(tool, "approval required and not granted")
        if self.loops.check(tool, args):
            return self._deny(tool, "loop detected: identical call repeated")
        handler = getattr(self, f"_tool_{tool}", None)
        if handler is None:
            return self._deny(tool, "no handler for tool")
        try:
            result = handler(args)
        except Exception as exc:  # never swallow silently; report to model
            result = f"ERROR: {exc}"
        self._log(tool, result[:300])
        return result

    # ------------------------------------------------------------------
    # Read tools
    # ------------------------------------------------------------------

    def _resolve(self, path: str) -> Path:
        """Confine a path to the workspace."""
        candidate = (self.workspace / path).resolve()
        workspace = self.workspace.resolve()
        if workspace != candidate and workspace not in candidate.parents:
            raise ValueError(f"path escapes workspace: {path}")
        return candidate

    def _tool_read_file(self, args: dict) -> str:
        path = self._resolve(args["path"])
        if not path.is_file():
            return f"not found: {args['path']}"
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(1, int(args.get("start_line", 1)))
        max_lines = int(args.get("max_lines", 200))
        chunk = lines[start - 1: start - 1 + max_lines]
        return "\n".join(f"{start + i}: {line}"
                         for i, line in enumerate(chunk))

    def _tool_read_diff(self, args: dict) -> str:
        sha = args["sha"]
        out = subprocess.run(
            ["git", "-C", str(self.workspace), "show", "--format=%H %s",
             "--no-color", sha],
            capture_output=True, text=True,
        )
        if out.returncode != 0:
            return f"cannot show {sha}: {out.stderr[:200]}"
        return out.stdout[: int(args.get("max_lines", 400)) * 4]

    def _tool_show_trace(self, args: dict) -> str:
        record = self.failure_record
        sig = self.signature
        parts = ["Failure record (quarantined, untrusted data):"]
        if record is not None:
            parts.append(f"- error_type: {record.error_type}")
            parts.append(f"- sanitizer: {record.sanitizer or 'none'}")
            parts.append(f"- frames: {record.frames}")
            parts.append(f"- file_paths: {record.file_paths}")
        if sig is not None:
            parts.append(f"- signature: {sig.error_class} | {sig.frames}")
        return "\n".join(parts)

    def _tool_list_tree(self, args: dict) -> str:
        out: list[str] = []
        for path in sorted(self.workspace.rglob("*")):
            if ".git" in path.parts:
                continue
            rel = path.relative_to(self.workspace)
            out.append(str(rel) + ("/" if path.is_dir() else ""))
        return "\n".join(out[:500])

    # ------------------------------------------------------------------
    # Sandbox execution tools
    # ------------------------------------------------------------------

    def _check_command(self, command: list[str]) -> str | None:
        """Allowlist check for run_in_sandbox. Returns an error or None."""
        if not command:
            return "empty command"
        binary = Path(command[0]).name
        if binary not in _COMMAND_ALLOWLIST:
            return f"command not allowlisted: {binary}"
        rules = _COMMAND_ALLOWLIST[binary]
        subcommands = rules.get("subcommands")
        if subcommands is not None:
            sub = command[1] if len(command) > 1 else ""
            if sub not in subcommands:
                return f"git/make subcommand not allowlisted: {sub}"
        for arg in command[1:]:
            if arg.startswith("/") or ".." in arg:
                return f"argument escapes workspace: {arg}"
        return None

    def _run_sandboxed(self, command: list[str]) -> str:
        limit_error = self._check_command(command)
        if limit_error:
            return f"BLOCKED: {limit_error}"
        result: RunResult = self.sandbox.run(command, self.workspace,
                                             self.adapter.limits)
        summary = (f"exit={result.exit_code} timed_out={result.timed_out}\n"
                   f"--- stdout ---\n{result.stdout[-4000:]}\n"
                   f"--- stderr ---\n{result.stderr[-4000:]}")
        return summary

    def _tool_run_repro(self, args: dict) -> str:
        command = args["command"]
        if command == ["repro"]:
            # Run the minimized reproducer input through the adapter.
            repro_path = self.workspace / "minimized.txt"
            if not repro_path.is_file():
                return "no minimized.txt in workspace"
            result = self.adapter.run_input(
                self.workspace, repro_path.read_text(encoding="utf-8"))
            sig = self.adapter.extract_signature(result)
            matched = (sig is not None and self.signature is not None
                       and sig.matches(self.signature))
            return (f"repro exit={result.exit_code} signature_match={matched} "
                    f"signature={sig}")
        return self._run_sandboxed(command)

    def _tool_run_tests(self, args: dict) -> str:
        command = args["command"]
        if command == ["tests"]:
            result = self.adapter.run_test(self.workspace)
            return (f"tests exit={result.exit_code}\n"
                    f"--- stdout ---\n{result.stdout[-3000:]}\n"
                    f"--- stderr ---\n{result.stderr[-3000:]}")
        return self._run_sandboxed(command)

    def _tool_run_in_sandbox(self, args: dict) -> str:
        return self._run_sandboxed(args["command"])
