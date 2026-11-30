"""State machine (B5.1) and the end-to-end agent loop.

States: WATCH -> TRIAGE -> REPRODUCE -> MINIMIZE -> BISECT -> DIAGNOSE
-> FIX+VERIFY -> REPORT -> CLOSE. Terminal states: FIX_VERIFIED,
REVERT_VERIFIED, DIAGNOSIS_ONLY, ABSTAINED, KILLED, FAILED (B2).

The machine is explicit and every transition is audited. Any failure at
any stage degrades to a labelled terminal state — never a fabricated
report.
"""

from __future__ import annotations

import datetime
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..audit.log import AuditLog
from ..audit.trace_export import export_trace_md
from ..guard.budget import Budget
from ..guard.killswitch import KillSwitch
from ..models import (
    Classification,
    Incident,
    IncidentStatus,
    PipelineState,
)
from ..store import Store

# Valid transitions (explicit whitelist).
_TRANSITIONS: dict[PipelineState, set[PipelineState]] = {
    PipelineState.WATCH: {PipelineState.TRIAGE, PipelineState.CLOSE},
    PipelineState.TRIAGE: {PipelineState.REPRODUCE, PipelineState.CLOSE},
    PipelineState.REPRODUCE: {PipelineState.MINIMIZE, PipelineState.CLOSE},
    PipelineState.MINIMIZE: {PipelineState.BISECT, PipelineState.CLOSE},
    PipelineState.BISECT: {PipelineState.DIAGNOSE, PipelineState.CLOSE},
    PipelineState.DIAGNOSE: {PipelineState.FIX_VERIFY, PipelineState.CLOSE},
    PipelineState.FIX_VERIFY: {PipelineState.REPORT, PipelineState.CLOSE},
    PipelineState.REPORT: {PipelineState.CLOSE},
    PipelineState.CLOSE: set(),
}


class InvalidTransition(Exception):
    """The requested state transition is not allowed."""


class StateMachine:
    """Explicit WATCH..CLOSE machine; transitions are audited + checkpointed."""

    def __init__(self, incident: Incident, store: Store, audit: AuditLog,
                 run_id: str) -> None:
        self.incident = incident
        self.store = store
        self.audit = audit
        self.run_id = run_id

    def can_transition(self, target: PipelineState) -> bool:
        return target in _TRANSITIONS[self.incident.state]

    def transition(self, target: PipelineState, *, note: str = "") -> None:
        if not self.can_transition(target):
            raise InvalidTransition(
                f"{self.incident.state} -> {target} not allowed")
        old = self.incident.state
        self.incident.state = target
        self.store.save_incident(self.incident)
        self.audit.append(
            run_id=self.run_id, phase=target.value, actor="system",
            event="transition",
            result_summary=f"{old.value} -> {target.value}"
            + (f" ({note})" if note else ""))

    def close(self, status: IncidentStatus, *, reason: str = "") -> None:
        self.transition(PipelineState.CLOSE, note=reason)
        self.incident.status = status
        self.incident.finished_at = datetime.datetime.now(
            tz=datetime.UTC).isoformat()
        self.incident.error = reason
        self.incident.abstain_reason = (reason
                                        if status == IncidentStatus.ABSTAINED
                                        else self.incident.abstain_reason)
        self.store.save_incident(self.incident)
        self.audit.append(
            run_id=self.run_id, phase="close", actor="system",
            event="closed", result_summary=f"status={status.value} {reason}")


@dataclass
class AgentDeps:
    """Everything the agent loop needs, wired once."""

    settings: Any
    store: Store
    audit: AuditLog
    budget: Budget
    kill_switch: KillSwitch
    sandbox: Any
    forge: Any
    adapter: Any
    llm: Any
    work_root: Path

    def fresh_workspace(self, sha: str) -> Path:
        """Checkout sha into a throwaway workspace (fresh per phase use)."""
        ws = self.work_root / f"ws-{sha[:12]}"
        if ws.exists():
            shutil.rmtree(ws)
        subprocess.run(["git", "clone", "-q", self.forge.bare, str(ws)],
                       check=True)
        subprocess.run(["git", "-C", str(ws), "checkout", "-q", sha],
                       check=True)
        return ws


@dataclass
class RunSummary:
    incident: Incident
    status: IncidentStatus
    report: str = ""
    capsule_dir: str = ""
    trace_path: str = ""


def run_incident(
    deps: AgentDeps,
    *,
    repo: str,
    sha: str,
    event: str = "pull_request",
    run_id: str = "",
    logs: str = "",
    artifacts: dict | None = None,
) -> RunSummary:
    """Run the full agent loop for one failing CI event."""
    settings = deps.settings
    run_id = run_id or (
        f"{repo}-{sha[:12]}-"
        f"{datetime.datetime.now(tz=datetime.UTC).strftime('%Y%m%d%H%M%S')}")
    incident = Incident(run_id=run_id, repo=repo, sha=sha)
    deps.store.save_incident(incident)
    deps.audit.append(
        run_id=run_id, phase="watch", actor="system",
        event="incident_started", result_summary=event)
    incident.llm_mode_used = deps.llm.mode

    sm = StateMachine(incident, deps.store, deps.audit, run_id)
    work_root = deps.work_root / run_id
    work_root.mkdir(parents=True, exist_ok=True)

    def finish(status: IncidentStatus, *, note: str = "") -> RunSummary:
        sm.close(status, reason=note)
        entries = deps.audit.read_entries()
        trace = export_trace_md(incident, entries, work_root)
        return RunSummary(incident=incident, status=status,
                          trace_path=str(trace))

    # ------------------------------------------------------------------
    # WATCH -> TRIAGE
    # ------------------------------------------------------------------
    sm.transition(PipelineState.TRIAGE)
    if deps.kill_switch.is_killed():
        return finish(IncidentStatus.KILLED, note="kill switch at triage")

    from .triage import triage as triage_phase

    if not logs:
        logs = deps.forge.fetch_logs(deps.forge.run_for_sha(sha))
    outcome = triage_phase(logs, deps.llm, run_id=run_id)
    incident.classification = outcome.classification
    incident.confidence = outcome.confidence
    incident.log_excerpt = outcome.record.excerpt[:2000]
    incident.failure_type = outcome.record.error_type

    if outcome.classification in (Classification.INFRA,
                                  Classification.UNKNOWN) or outcome.confidence < 0.3:
        incident.abstain_reason = f"{outcome.classification.value}: {outcome.reason}"
        return finish(IncidentStatus.ABSTAINED,
                      note=incident.abstain_reason)
    if outcome.classification == Classification.FLAKY:
        incident.abstain_reason = "flaky failure: no deterministic reproducer"
        return finish(IncidentStatus.ABSTAINED, note=incident.abstain_reason)

    # ------------------------------------------------------------------
    # TRIAGE -> REPRODUCE
    # ------------------------------------------------------------------
    sm.transition(PipelineState.REPRODUCE)
    from .reproduce import Reproducer

    run = deps.forge.run_for_sha(sha)
    if run is None:
        incident.abstain_reason = "forge has no run record for this sha"
        return finish(IncidentStatus.ABSTAINED, note=incident.abstain_reason)
    artifacts = artifacts or deps.forge.fetch_artifacts(run)

    ws = deps.fresh_workspace(sha)
    repro = Reproducer(deps.sandbox, deps.adapter, settings,
                       deps.budget, deps.kill_switch)
    build = deps.adapter.build(ws)
    if build.exit_code != 0:
        incident.abstain_reason = (
            f"target does not build at the failing sha: {build.stderr[-200:]}")
        shutil.rmtree(ws, ignore_errors=True)
        return finish(IncidentStatus.ABSTAINED, note=incident.abstain_reason)
    rec = repro.reproduce(ws, artifacts, logs)
    if not rec.deterministic or rec.signature is None:
        incident.abstain_reason = (
            f"not deterministically reproduced ({rec.source}): {rec.details}")
        shutil.rmtree(ws, ignore_errors=True)
        return finish(IncidentStatus.ABSTAINED, note=incident.abstain_reason)

    signature = rec.signature
    assert signature is not None  # guaranteed by the deterministic check
    incident.signature = signature
    incident.minimized_repro_path = rec.repro_path
    incident.original_size_bytes = rec.original_size

    # ------------------------------------------------------------------
    # MINIMIZE
    # ------------------------------------------------------------------
    sm.transition(PipelineState.MINIMIZE)
    rec = repro.minimize(ws, rec)
    incident.minimized_size_bytes = rec.minimized_size
    minimized_text = rec.minimized or rec.repro_text or ""

    # ------------------------------------------------------------------
    # BISECT
    # ------------------------------------------------------------------
    sm.transition(PipelineState.BISECT)
    from .bisect import bisect

    good = deps.forge.last_green_sha(sha)
    if good is None:
        incident.abstain_reason = "no last-green sha to bisect against"
        shutil.rmtree(ws, ignore_errors=True)
        return finish(IncidentStatus.ABSTAINED, note=incident.abstain_reason)
    incident.last_green_sha = good

    def oracle(sha_under_test: str) -> str:
        from .bisect import UNBUILDABLE, fresh_workspace

        test_ws = fresh_workspace(deps.forge.bare, sha_under_test, work_root)
        try:
            build = deps.adapter.build(test_ws)
            if build.exit_code != 0:
                return UNBUILDABLE
            if rec.mode == "test_failure":
                res = deps.adapter.run_test(test_ws)
            else:
                res = deps.adapter.run_input(test_ws, minimized_text)
            sig = deps.adapter.extract_signature(res)
            if sig is None:
                return "pass"
            if rec.mode == "test_failure":
                return "fail" if res.exit_code != 0 else "pass"
            return "fail" if sig.matches(signature) else "pass"
        finally:
            shutil.rmtree(test_ws, ignore_errors=True)

    result = bisect(deps.forge.bare, good, sha, oracle, work_root,
                    deps.budget, deps.kill_switch)
    if not result.verified or result.culprit is None:
        incident.abstain_reason = f"bisect failed: {result.reason}"
        shutil.rmtree(ws, ignore_errors=True)
        return finish(IncidentStatus.ABSTAINED, note=incident.abstain_reason)
    culprit_sha = result.culprit
    incident.culprit_sha = culprit_sha
    incident.meta["bisect_checked"] = len(result.checked)
    incident.meta["bisect_skipped"] = len(result.skipped)
    shutil.rmtree(ws, ignore_errors=True)

    culprit_ws = deps.fresh_workspace(culprit_sha)
    subject = subprocess.run(
        ["git", "-C", str(culprit_ws), "log", "-1", "--format=%s"],
        capture_output=True, text=True).stdout.strip()
    incident.meta["culprit_subject"] = subject

    # ------------------------------------------------------------------
    # DIAGNOSE
    # ------------------------------------------------------------------
    sm.transition(PipelineState.DIAGNOSE)
    if deps.kill_switch.is_killed():
        shutil.rmtree(culprit_ws, ignore_errors=True)
        return finish(IncidentStatus.KILLED, note="kill switch at diagnose")

    from .diagnose import Diagnoser, DiagnosisContext

    culprit_diff = subprocess.run(
        ["git", "-C", str(culprit_ws), "show", "--format=%H %s",
         "--no-color", culprit_sha],
        capture_output=True, text=True).stdout
    diag = Diagnoser(deps.llm, deps.sandbox, deps.adapter, settings,
                     deps.budget, deps.kill_switch, deps.audit, run_id)
    ctx = DiagnosisContext(
        workspace=culprit_ws, culprit_sha=culprit_sha,
        culprit_subject=subject, culprit_diff=culprit_diff,
        failure_record=outcome.record, signature=signature,
        minimized_repro=minimized_text,
    )
    diagnosis = diag.diagnose(ctx)
    incident.root_cause = diagnosis.root_cause
    incident.root_cause_location = diagnosis.location
    incident.proposed_fix_diff = diagnosis.fix_diff
    incident.meta["diagnosis_llm_used"] = diagnosis.llm_used
    incident.meta["diagnosis_notes"] = diagnosis.notes

    # ------------------------------------------------------------------
    # FIX+VERIFY
    # ------------------------------------------------------------------
    sm.transition(PipelineState.FIX_VERIFY)
    if deps.kill_switch.is_killed():
        shutil.rmtree(culprit_ws, ignore_errors=True)
        return finish(IncidentStatus.KILLED, note="kill switch at verify")

    from .fixverify import verify_fix

    verification = verify_fix(
        deps.sandbox, deps.adapter, culprit_ws, culprit_sha,
        diagnosis.fix_diff, minimized_text, signature,
        deps.budget, deps.kill_switch, deps.audit, run_id=run_id,
        work_root=work_root,
    )
    receipts = verification.receipts
    incident.meta["fix_receipts"] = [r.model_dump() for r in receipts]
    shutil.rmtree(culprit_ws, ignore_errors=True)

    if verification.verified and verification.candidate == "model_patch":
        incident.fix_verified = True
        final = IncidentStatus.FIX_VERIFIED
    elif verification.verified:
        incident.revert_verified = True
        final = IncidentStatus.REVERT_VERIFIED
    else:
        incident.meta["verify_failures"] = verification.failures
        final = IncidentStatus.DIAGNOSIS_ONLY

    # ------------------------------------------------------------------
    # REPORT
    # ------------------------------------------------------------------
    sm.transition(PipelineState.REPORT)
    from .capsule import create_capsule
    from .report import REPORT_VERSION, build_report

    injection_hits = _injection_events(deps.audit.read_entries(), run_id)
    report = build_report(
        incident, receipts, injection_hits,
        trace_path=str(work_root / f"run-{run_id}" / "trace.md"),
        not_verified=verification.failures or None)
    capsule = create_capsule(
        incident, minimized_text, signature,
        build_identity={
            "compiler": "gcc (as configured by adapter)",
            "flags": " ".join(deps.adapter.build_command(culprit_ws or work_root)[1:]),
            "image_digest": receipts[0].image_digest if receipts else "",
        },
        seed_corpus=["capsule-seed"], constraints={"network": "none"},
        report_md=report, trace_json=incident.model_dump(),
        bare_repo=deps.forge.bare, out_dir=work_root / "capsules")
    incident.report = report
    incident.meta["capsule"] = str(capsule)

    # Idempotent comment: never posted twice (B5.8).
    if not incident.comment_posted:
        try:
            run_for_comment = deps.forge.run_for_sha(sha)
            deps.forge.post_comment(run_for_comment, report)
            incident.comment_posted = True
            incident.comment_idempotency_key = incident.idempotency_key(
                REPORT_VERSION)
            deps.store.save_incident(incident)
        except Exception as exc:  # comment failure never blocks the report
            deps.audit.append(
                run_id=run_id, phase="report", actor="system",
                event="comment_failed", result_summary=str(exc))

    incident.status = final
    deps.store.save_incident(incident)
    return finish(final, note=f"capsule: {capsule}")


def _injection_events(entries: list[dict], run_id: str) -> list[str]:
    """Summarise injection-detection events for the report."""
    hits: list[str] = []
    for entry in entries:
        if entry.get("run_id") != run_id:
            continue
        if entry.get("event") in ("injection_detected", "policy_denied"):
            summary = entry.get("result_summary", "")
            hits.append(f"{entry['event']}: {summary}")
    return hits[:10]
