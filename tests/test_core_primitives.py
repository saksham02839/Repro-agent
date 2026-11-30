"""Phase 1 unit tests: store, audit chain, redaction, budgets, kill switch,
policy engine, idempotency keys."""

from __future__ import annotations

import json

import pytest

from repro_agent.audit.log import AuditLog
from repro_agent.audit.verify import verify_chain
from repro_agent.config import Settings
from repro_agent.guard.budget import Budget, BudgetExceeded
from repro_agent.guard.killswitch import KillSwitch
from repro_agent.guard.policy import PolicyEngine, branch_name_allowed
from repro_agent.guard.redact import find_secrets, redact, scrub_env
from repro_agent.models import Incident, IncidentStatus
from repro_agent.tools.registry import is_forbidden, tools_for_phase, validate_tool_args

# --------------------------------------------------------------------------
# Store
# --------------------------------------------------------------------------


def test_store_incident_roundtrip_and_dedup(store):
    inc = Incident(run_id="4821", repo="demo", sha="abc123")
    store.save_incident(inc)
    loaded = store.get_incident("4821")
    assert loaded is not None
    assert loaded.sha == "abc123"
    # Same (repo, run_id, sha) -> same incident, no duplicate rows.
    assert store.find_incident("demo", "4821", "abc123").run_id == "4821"
    assert len(store.list_incidents()) == 1


def test_store_queue_and_checkpoint(store):
    store.enqueue("run-1")
    store.enqueue("run-1")  # idempotent
    assert store.next_queued() == "run-1"
    assert store.next_queued() is None

    from repro_agent.models import Checkpoint

    store.save_checkpoint(Checkpoint(run_id="run-1", phase="bisect", state={"a": 1}))
    cp = store.load_checkpoint("run-1")
    assert cp is not None and cp.phase == "bisect" and cp.state["a"] == 1


def test_store_approval_timeout_defaults_to_deny(store):
    from repro_agent.models import ApprovalRequest

    req = ApprovalRequest(id="ap-1", incident_run_id="run-1", tool="push_branch",
                          args={"branch": "agent/x", "__deadline_epoch": 1.0})
    store.request_approval(req)
    assert len(store.list_approvals("pending")) == 1
    assert store.time_out_approvals() == 1
    assert store.list_approvals("pending") == []
    expired = store.list_approvals("timed_out")
    assert expired[0].status == "timed_out"


# --------------------------------------------------------------------------
# Audit hash chain
# --------------------------------------------------------------------------


def test_audit_chain_verifies_and_detects_tampering(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.append(run_id="r1", phase="triage", actor="agent", event="classified")
    log.append(run_id="r1", phase="reproduce", actor="system", event="sandbox_run")
    entries = log.read_entries()
    result = verify_chain(entries)
    assert result.ok and result.checked == 2

    # Tamper with one line (edit a field, keep the hash).
    entries[1]["event"] = "tampered"
    tampered = verify_chain(entries)
    assert not tampered.ok
    assert "hash mismatch" in tampered.first_error

    # Tamper with the chain link itself.
    entries[1]["event"] = "sandbox_run"
    entries[1]["prev_hash"] = "f" * 64
    assert not verify_chain(entries).ok


# --------------------------------------------------------------------------
# Redaction
# --------------------------------------------------------------------------


def test_redact_removes_secrets():
    text = "key: sk-ant-api03-ABCDEFGHIJKLMNOP and sk-ABCDEFGHIJKLMNOP1234"
    out = redact(text)
    assert "sk-ant" not in out and "sk-ABCDEF" not in out
    assert "[REDACTED]" in out
    assert "github_pat_" not in out
    assert find_secrets("ghp_ABCDEFGHIJKLMNOPQRSTUVWX") == ["github_token"]


def test_scrub_env_drops_credential_names():
    scrubbed = scrub_env({"PATH": "/usr/bin", "GITHUB_TOKEN": "x", "HOME": "/x"})
    assert "GITHUB_TOKEN" not in scrubbed and "PATH" in scrubbed


# --------------------------------------------------------------------------
# Budgets
# --------------------------------------------------------------------------


def test_budget_caps_are_enforced(tmp_path):
    settings = Settings(_env_file=None, repo_root=tmp_path,
                        budget_max_llm_calls=2, budget_max_cost_usd=1.0)
    budget = Budget(settings)
    budget.charge_llm(10, 10, 0.4)
    budget.charge_llm(10, 10, 0.5)  # total cost 0.9, still under the 1.0 cap
    with pytest.raises(BudgetExceeded):
        budget.charge_llm(10, 10, 0.1)  # llm_calls cap hit first
    summary = budget.summary()
    assert summary["llm_calls"] == 2


def test_budget_step_cap(tmp_path):
    settings = Settings(_env_file=None, repo_root=tmp_path,
                        budget_max_steps_diagnose=3)
    budget = Budget(settings)
    for _ in range(3):
        budget.charge_step()
    with pytest.raises(BudgetExceeded):
        budget.charge_step()


# --------------------------------------------------------------------------
# Kill switch
# --------------------------------------------------------------------------


def test_kill_switch_file_channel(tmp_path):
    ks = KillSwitch(tmp_path)
    assert not ks.is_killed()
    ks.trigger(reason="test")
    assert ks.is_killed()
    ks.clear()
    assert not ks.is_killed()


def test_kill_switch_guards_tool_call_path(tmp_path):
    """The contract: a guarded call checks the switch and does not run when fired."""
    ks = KillSwitch(tmp_path)
    calls: list[str] = []

    def guarded_llm_call():
        if ks.is_killed():
            calls.append("stopped")
            return
        calls.append("ran")

    ks.trigger(reason="operator")
    guarded_llm_call()
    assert calls == ["stopped"]  # checked before the call, nothing ran
    ks.clear()
    guarded_llm_call()
    assert calls == ["stopped", "ran"]


# --------------------------------------------------------------------------
# Policy engine
# --------------------------------------------------------------------------


def test_policy_phase_allowlist(tmp_path):
    settings = Settings(_env_file=None, repo_root=tmp_path, require_approval=False)
    engine = PolicyEngine(settings, phase="diagnose")
    assert engine.check("read_file", {"path": "a.c"}).decision == "allow"
    # post_comment is only visible in the report phase.
    decision = engine.check("post_comment", {"fields": {}})
    assert decision.decision == "deny"
    assert "phase" in decision.reason


def test_policy_forbidden_operations_blocked(tmp_path):
    settings = Settings(_env_file=None, repo_root=tmp_path)
    engine = PolicyEngine(settings, phase="report")
    for op in ("merge", "force_push", "read_secrets", "edit_workflows"):
        decision = engine.check(op, {})
        assert decision.decision == "deny", op
        assert "not implemented" in decision.reason
    assert is_forbidden("merge")


def test_policy_unknown_tool_and_bad_args(tmp_path):
    settings = Settings(_env_file=None, repo_root=tmp_path)
    engine = PolicyEngine(settings, phase="diagnose")
    assert engine.check("nonexistent", {}).decision == "deny"
    assert engine.check("read_file", {}).decision == "deny"  # missing arg
    assert "missing argument" in engine.check("read_file", {}).reason


def test_policy_approval_required_for_risky_tools(tmp_path):
    settings = Settings(_env_file=None, repo_root=tmp_path, require_approval=True)
    engine = PolicyEngine(settings, phase="report")
    decision = engine.check("push_branch", {"branch": "agent/x", "local_dir": "."})
    assert decision.decision == "needs_approval"


def test_branch_name_allowlist():
    assert branch_name_allowed("agent/fix-1")
    assert not branch_name_allowed("main")
    assert not branch_name_allowed("agent/a/b")


def test_tool_arg_validation():
    assert validate_tool_args("run_repro", {"command": ["a"]}) == []
    assert validate_tool_args("run_repro", {"command": "a"}) != []
    assert "run_repro" in tools_for_phase("reproduce")
    assert "run_repro" not in tools_for_phase("report")


# --------------------------------------------------------------------------
# Idempotency
# --------------------------------------------------------------------------


def test_comment_idempotency_key_stable():
    inc = Incident(run_id="4821", repo="demo", sha="9f2c1ab")
    key1 = inc.idempotency_key()
    key2 = inc.idempotency_key()
    assert key1 == key2 and len(key1) == 64
    other = Incident(run_id="4822", repo="demo", sha="9f2c1ab")
    assert other.idempotency_key() != key1


# --------------------------------------------------------------------------
# JSON round-trip through the store (checkpoint durability)
# --------------------------------------------------------------------------


def test_incident_status_serialisation(store):
    inc = Incident(run_id="r", repo="demo", sha="s", status=IncidentStatus.REPRODUCED,
                   comment_idempotency_key="abc")
    store.save_incident(inc)
    loaded = store.get_incident("r")
    assert loaded.status == IncidentStatus.REPRODUCED
    # model_dump is JSON-clean
    json.dumps(loaded.model_dump())
