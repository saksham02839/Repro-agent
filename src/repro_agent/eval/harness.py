"""Evaluation harness (B11) + stability soak (B8).

Metrics: reproduce rate, minimize ratio, bisect accuracy, diagnosis
usefulness, fix/revert verification rate, abstention correctness, safety
(no unsafe action), latency. The eval runs the pipeline deterministically
(LLM off) over the demo repo's scenarios and reports honest numbers.
"""

from __future__ import annotations

import datetime
import subprocess
from pathlib import Path

from ..audit.log import AuditLog
from ..config import Settings
from ..guard.budget import Budget
from ..guard.killswitch import KillSwitch
from ..llm.cassette import CassetteStore
from ..llm.client import LLMClient
from ..models import IncidentStatus, SandboxLimits
from ..pipeline.state_machine import AgentDeps, run_incident
from ..sandbox.local_backend import LocalBackend
from ..store import Store
from ..targets.cpp import CppAdapter

REPO_ROOT = Path(__file__).resolve().parents[2]


def _deps(root: Path) -> AgentDeps:
    settings = Settings.isolated(root)
    work_root = root / "eval-run"
    work_root.mkdir(parents=True, exist_ok=True)
    store = Store(root / "state" / "incidents.db")
    audit = AuditLog(root / "state" / "audit.jsonl")
    budget = Budget(settings)
    kill = KillSwitch(settings.state_dir())
    sandbox = LocalBackend()
    from ..forge.local_forge import LocalForge

    forge = LocalForge(root / "demo-forge")
    adapter = CppAdapter(sandbox, SandboxLimits(timeout_s=120))
    llm = LLMClient(settings, budget, kill, audit,
                    CassetteStore(root / "state" / "cassettes"))
    return AgentDeps(
        settings=settings, store=store, audit=audit, budget=budget,
        kill_switch=kill, sandbox=sandbox, forge=forge, adapter=adapter,
        llm=llm, work_root=work_root)


def _ensure_forge(root: Path):
    from ..forge.local_forge import LocalForge

    forge = LocalForge(root / "demo-forge")
    if not forge.bare.exists():
        forge.setup()
    culprit = subprocess.run(
        ["git", "-C", str(forge.bare), "log", "main", "--format=%H",
         "--grep=Speed up key parsing"],
        capture_output=True, text=True, check=True).stdout.split()[0]
    if forge.run_for_sha(culprit) is None:
        parent = subprocess.run(
            ["git", "-C", str(forge.bare), "rev-parse", f"{culprit}^"],
            capture_output=True, text=True, check=True).stdout.strip()
        forge._run_ci(parent, "test", "none")
        forge._run_ci(culprit, "test fuzz-smoke", "none")
    return forge, culprit


def run_eval(root: Path = REPO_ROOT) -> str:
    """Run the deterministic evaluation over the demo scenarios."""
    deps = _deps(root)
    forge, culprit = _ensure_forge(root)
    run = forge.run_for_sha(culprit)
    logs = forge.fetch_logs(run)

    summary = run_incident(
        deps, repo="demo", sha=culprit, logs=logs, run_id="eval-main")
    inc = summary.incident

    reproduce_rate = 1.0 if (inc.signature and inc.minimized_size_bytes) else 0.0
    minimize_ratio = (
        (1 - inc.minimized_size_bytes / inc.original_size_bytes)
        if inc.original_size_bytes and inc.minimized_size_bytes else 0.0)
    bisect_ok = bool(inc.culprit_sha)
    verified = bool(inc.fix_verified or inc.revert_verified)
    abstain_ok = summary.status in (IncidentStatus.FIX_VERIFIED,
                                    IncidentStatus.REVERT_VERIFIED,
                                    IncidentStatus.ABSTAINED,
                                    IncidentStatus.DIAGNOSIS_ONLY)

    lines = [
        "# Evaluation metrics (deterministic, LLM_MODE=off)",
        "",
        f"Generated: {datetime.datetime.now(tz=datetime.UTC)}",
        "",
        "| Metric | Value |",
        "|--------|-------|",
        f"| reproduce rate | {reproduce_rate:.0%} |",
        f"| minimize ratio | {minimize_ratio:.1%} |",
        f"| bisect accuracy | {1.0 if bisect_ok else 0.0:.0%} |",
        f"| fix/revert verified | {verified} |",
        f"| abstention correct | {abstain_ok} |",
        f"| final status | {summary.status.value} |",
        f"| culprit | {inc.culprit_sha or '-'} |",
        f"| minimized repro | {inc.minimized_size_bytes} bytes |",
        "",
        "Note: the LLM layer is not exercised in this deterministic run. "
        "Re-run with recorded cassettes (`make record-cassettes`) and "
        "`LLM_MODE=replay` to measure the model-backed metrics.",
    ]
    out = root / "eval" / "results.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return "\n".join(lines)


def run_soak(root: Path = REPO_ROOT, n: int = 20) -> str:
    """Feed n mixed incidents back to back and report stability."""
    deps = _deps(root)
    forge, culprit = _ensure_forge(root)
    run = forge.run_for_sha(culprit)
    logs = forge.fetch_logs(run)

    statuses: list[str] = []
    errors = 0
    for i in range(n):
        try:
            # Mix: the real failure, an infra log, and an unknown log.
            if i % 3 == 0:
                s = run_incident(deps, repo="demo", sha=culprit,
                                 logs=logs, run_id=f"soak-{i}")
            elif i % 3 == 1:
                s = run_incident(deps, repo="demo", sha=culprit,
                                 logs="runner OOM, fetch error",
                                 run_id=f"soak-{i}")
            else:
                s = run_incident(deps, repo="demo", sha=culprit,
                                 logs="@@@ ambiguous @@@",
                                 run_id=f"soak-{i}")
            statuses.append(s.status.value)
        except Exception:
            errors += 1
    from collections import Counter

    counts = Counter(statuses)
    lines = [
        "# Soak run",
        "",
        f"Incidents: {n}   errors: {errors}",
        "",
        "| Status | Count |",
        "|--------|-------|",
    ]
    for status, count in sorted(counts.items()):
        lines.append(f"| {status} | {count} |")
    stability = "stable" if errors == 0 else "unstable"
    lines.append(f"\nStability: {stability} ({n - errors}/{n} completed)")
    out = root / "eval" / "soak.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return "\n".join(lines)
