"""Readable per-incident trace export (B7.9).

The JSONL audit log is machine-facing; trace.md is the human-readable
narrative of one incident, written at CLOSE time.
"""

from __future__ import annotations

from pathlib import Path

from ..models import Incident, utcnow


def export_trace_md(incident: Incident, audit_entries: list[dict], out_dir: Path) -> Path:
    """Write traces/<run_id>/trace.md from the incident + its audit entries."""
    run_dir = out_dir / f"run-{incident.run_id}"
    run_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# Trace — run {incident.run_id}",
        "",
        f"- repo: `{incident.repo}`",
        f"- failing sha: `{incident.sha}`",
        f"- last green sha: `{incident.last_green_sha or 'unknown'}`",
        f"- final status: **{incident.status.value}**",
        f"- llm mode used: `{incident.llm_mode_used or 'n/a'}`",
        f"- generated: {utcnow()}",
        "",
        "## Timeline",
        "",
    ]
    for entry in audit_entries:
        if entry.get("run_id") != incident.run_id:
            continue
        tool = f" `{entry['tool']}`" if entry.get("tool") else ""
        decision = f" decision={entry['decision']}" if entry.get("decision") else ""
        lines.append(
            f"- **{entry['ts']}** [{entry['phase']}] {entry['event']}{tool}{decision}"
            + (f" — {entry.get('result_summary', '')}" if entry.get("result_summary") else "")
        )
    lines += ["", "## Findings", ""]
    if incident.root_cause:
        lines.append(f"- root cause: {incident.root_cause}")
    if incident.root_cause_location:
        lines.append(f"- location: `{incident.root_cause_location}`")
    if incident.culprit_sha:
        lines.append(f"- culprit: `{incident.culprit_sha}`")
    if incident.abstain_reason:
        lines.append(f"- abstained: {incident.abstain_reason}")
    if incident.error:
        lines.append(f"- error: {incident.error}")
    trace_path = run_dir / "trace.md"
    trace_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return trace_path
