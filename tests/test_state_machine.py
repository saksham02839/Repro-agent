"""Phase 5 tests: the state machine transitions + end-to-end agent loop."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from repro_agent.audit.log import AuditLog
from repro_agent.config import Settings
from repro_agent.guard.budget import Budget
from repro_agent.guard.killswitch import KillSwitch
from repro_agent.llm.cassette import CassetteStore
from repro_agent.llm.client import LLMClient
from repro_agent.models import (
    Incident,
    IncidentStatus,
    PipelineState,
    SandboxLimits,
)
from repro_agent.pipeline.state_machine import (
    AgentDeps,
    InvalidTransition,
    StateMachine,
    run_incident,
)
from repro_agent.sandbox.local_backend import LocalBackend
from repro_agent.store import Store
from repro_agent.targets.cpp import CppAdapter

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_deps(tmp_path, forge, *, llm_mode="off"):
    settings = Settings(_env_file=None, repo_root=tmp_path)
    store = Store(tmp_path / "incidents.db")
    audit = AuditLog(tmp_path / "audit.jsonl")
    budget = Budget(settings)
    kill = KillSwitch(settings.state_dir())
    sandbox = LocalBackend()
    adapter = CppAdapter(sandbox, SandboxLimits(timeout_s=120))
    llm = LLMClient(settings, budget, kill, audit,
                    CassetteStore(tmp_path / "cassettes"))
    deps = AgentDeps(
        settings=settings, store=store, audit=audit, budget=budget,
        kill_switch=kill, sandbox=sandbox, forge=forge, adapter=adapter,
        llm=llm, work_root=tmp_path / "work")
    return deps


# --------------------------------------------------------------------------
# Transitions
# --------------------------------------------------------------------------


def test_transitions_follow_whitelist(tmp_path):
    store = Store(tmp_path / "i.db")
    audit = AuditLog(tmp_path / "a.jsonl")
    inc = Incident(run_id="r1", repo="x", sha="abc")
    sm = StateMachine(inc, store, audit, "r1")
    assert sm.can_transition(PipelineState.TRIAGE)
    sm.transition(PipelineState.TRIAGE)
    assert inc.state == PipelineState.TRIAGE
    # Skipping two steps is illegal.
    with pytest.raises(InvalidTransition):
        sm.transition(PipelineState.BISECT)
    # Close from anywhere is legal; close() sets the terminal status.
    sm.close(IncidentStatus.DIAGNOSIS_ONLY, reason="test close")
    assert inc.state == PipelineState.CLOSE
    assert inc.status == IncidentStatus.DIAGNOSIS_ONLY
    # Terminal: nothing leaves CLOSE.
    with pytest.raises(InvalidTransition):
        sm.transition(PipelineState.TRIAGE)
    # Closed incident is checkpointed in the store.
    stored = store.get_incident("r1")
    assert stored is not None and stored.status != IncidentStatus.PENDING


# --------------------------------------------------------------------------
# End-to-end loop (LLM off -> deterministic fallback -> REVERT_VERIFIED)
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def e2e_env(tmp_path_factory):
    from repro_agent.forge.local_forge import LocalForge

    root = tmp_path_factory.mktemp("e2e")
    f = LocalForge(root)
    f.setup()
    culprit = subprocess.run(
        ["git", "-C", str(f.bare), "log", "main", "--format=%H",
         "--grep=Speed up key parsing"],
        capture_output=True, text=True, check=True,
    ).stdout.split()[0]
    f._run_ci(culprit, "test fuzz-smoke", "none")
    # A green run at the culprit's parent so last_green_sha resolves.
    parent = subprocess.run(
        ["git", "-C", str(f.bare), "rev-parse", f"{culprit}^"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    f._run_ci(parent, "test", "none")
    run = f.run_for_sha(culprit)
    logs = f.fetch_logs(run)
    deps = _make_deps(root, f)
    return f, culprit, deps, logs


def test_end_to_end_llm_off_revert_verified(e2e_env):
    f, culprit, deps, logs = e2e_env
    summary = run_incident(
        deps, repo="demo", sha=culprit, logs=logs, run_id="e2e-1")
    assert summary.status == IncidentStatus.REVERT_VERIFIED
    inc = summary.incident
    assert inc.culprit_sha == culprit
    assert inc.revert_verified
    assert inc.root_cause  # deterministic fallback diagnosis
    assert "llm_mode=off" in inc.meta.get("diagnosis_notes", "").lower()
    assert inc.signature is not None
    assert inc.original_size_bytes > inc.minimized_size_bytes > 0
    assert inc.comment_posted
    assert inc.finished_at
    # The state machine walked every phase.
    assert inc.state == PipelineState.CLOSE
    # The comment file exists on the forge.
    comment = f.comments_dir / f"ci-{culprit}.md"
    assert comment.is_file()
    body = comment.read_text(encoding="utf-8")
    assert "STATUS: REVERT_VERIFIED" in body
    assert "NOT verified" in body


def test_end_to_end_comment_idempotent(e2e_env):
    f, culprit, deps, logs = e2e_env
    # A second run of the same event is a new run_id; the store must keep
    # them separate and the machine must not raise.
    s1 = run_incident(deps, repo="demo", sha=culprit, logs=logs,
                      run_id="e2e-2a")
    s2 = run_incident(deps, repo="demo", sha=culprit, logs=logs,
                      run_id="e2e-2b")
    assert s1.status == s2.status == IncidentStatus.REVERT_VERIFIED
    assert s1.incident.run_id != s2.incident.run_id


def test_end_to_end_unreproducible_abstains(e2e_env, tmp_path):
    f, culprit, deps, logs = e2e_env
    # An infra-style log classifies as infra -> abstinence at triage.
    summary = run_incident(
        deps, repo="demo", sha=culprit,
        logs="Could not resolve host: github.com Connection refused",
        run_id="e2e-3")
    assert summary.status == IncidentStatus.ABSTAINED
    assert summary.incident.abstain_reason


def test_end_to_end_unknown_log_abstains(e2e_env):
    f, culprit, deps, logs = e2e_env
    # Garbage that rules cannot classify and the LLM is off -> unknown.
    summary = run_incident(
        deps, repo="demo", sha=culprit,
        logs="@@@ completely ambiguous output @@@",
        run_id="e2e-4")
    assert summary.status == IncidentStatus.ABSTAINED
    assert "unknown" in summary.incident.abstain_reason.lower()
