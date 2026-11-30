"""Policy engine (B7.3).

The enforcement layer: it decides, for every tool call, whether it is
allowed. Enforcement holds even if the model is fully compromised — the
model never gets a free shell on the host, and forbidden operations are not
implemented at all. A denied call is logged and refused, never obeyed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..config import Settings
from ..tools.registry import (
    ALL_TOOLS,
    get_tool,
    is_forbidden,
    tools_for_phase,
    validate_tool_args,
)

ALLOW = "allow"
DENY = "deny"
NEEDS_APPROVAL = "needs_approval"


@dataclass
class PolicyDecision:
    decision: str  # allow | deny | needs_approval
    reason: str = ""
    tool: str = ""


class PolicyEngine:
    """Phase-scoped allowlist + approval gate + forbidden-operation block."""

    def __init__(self, settings: Settings, phase: str = "diagnose") -> None:
        self.settings = settings
        self.phase = phase

    def set_phase(self, phase: str) -> None:
        self.phase = phase

    def visible_tools(self) -> list[str]:
        return sorted(tools_for_phase(self.phase))

    def check(self, tool_name: str, args: dict) -> PolicyDecision:
        """Decide a tool call. Anything outside the phase allowlist, any
        forbidden operation, and any risky tool without approval is refused."""
        # 1. Operations that do not exist in this agent at all.
        if is_forbidden(tool_name):
            return PolicyDecision(DENY, f"operation '{tool_name}' is not implemented", tool_name)
        spec = get_tool(tool_name)
        if spec is None:
            return PolicyDecision(DENY, f"unknown tool '{tool_name}'", tool_name)
        # 2. Per-phase allowlist: the tool must be visible in this phase.
        if self.phase not in spec["phases"]:
            return PolicyDecision(
                DENY, f"tool '{tool_name}' not allowed in phase '{self.phase}'", tool_name
            )
        # 3. Argument schema validation (no free-form escape hatches).
        arg_errors = validate_tool_args(tool_name, args)
        if arg_errors:
            return PolicyDecision(DENY, "; ".join(arg_errors), tool_name)
        # 4. Risky tools go through the approval queue unless REQUIRE_APPROVAL
        #    is off — in which case they are allowed only inside the sandbox
        #    path (push_branch / open_draft_pr are still bounded by branch
        #    naming and dry-run defaults downstream).
        if spec["approval"] and self.settings.require_approval:
            return PolicyDecision(
                NEEDS_APPROVAL, "tool is marked risky and approval is required", tool_name
            )
        return PolicyDecision(ALLOW, "", tool_name)


def branch_name_allowed(branch: str) -> bool:
    """Pushes are restricted to agent/* branches (B7.2)."""
    return branch.startswith("agent/") and "/" not in branch[len("agent/"):]


@dataclass
class ApprovalGate:
    """Tracks pending approvals for one incident while the policy engine runs.

    The orchestrator consults the store; this helper provides the pure
    decision logic used by both the CLI approve/deny and the pipeline.
    """

    approved: set[str] = field(default_factory=set)

    def grant(self, tool: str) -> None:
        self.approved.add(tool)

    def satisfied(self, tool: str) -> bool:
        return tool in self.approved


def all_tool_names() -> list[str]:
    return sorted(ALL_TOOLS)
