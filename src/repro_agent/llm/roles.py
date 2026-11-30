"""LLM role definitions (B4).

Each role has a pydantic output schema, its own model setting (fast/strong)
and a token budget. Roles: triage (fast), diagnose+fix (strong, tool-using
loop with a hard step cap), report writer (no tools).
"""

from __future__ import annotations

from pydantic import BaseModel


class RoleSpec(BaseModel):
    name: str
    model_setting: str  # fast | strong
    prompt_version: str
    max_tokens: int
    uses_tools: bool = False


TRIAGE_ROLE = RoleSpec(
    name="triage",
    model_setting="fast",
    prompt_version="1",
    max_tokens=1024,
    uses_tools=False,
)

DIAGNOSE_ROLE = RoleSpec(
    name="diagnose",
    model_setting="strong",
    prompt_version="1",
    max_tokens=4096,
    uses_tools=True,
)

REPORT_ROLE = RoleSpec(
    name="report",
    model_setting="fast",
    prompt_version="1",
    max_tokens=4096,
    uses_tools=False,
)


def model_for(settings, role: RoleSpec) -> str:
    """Model name for a role from the environment configuration."""
    if role.model_setting == "fast":
        return settings.llm_model_fast
    return settings.llm_model_strong
