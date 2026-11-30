"""REPORT phase (B5.8, B2).

A fixed template filled from structured fields, with a verification
receipts table and a mandatory "not verified" line. The comment's
idempotency key is a hash of (run_id, sha, report_version) so it can never
be posted twice.
"""

from __future__ import annotations

from ..models import Incident, Receipt

REPORT_VERSION = "1"


def build_report(
    incident: Incident,
    receipts: list[Receipt],
    injection_hits: list[str],
    trace_path: str = "",
    not_verified: list[str] | None = None,
) -> str:
    """Render the fixed report template from structured fields."""
    status = "FIX_VERIFIED" if incident.fix_verified else (
        "REVERT_VERIFIED" if incident.revert_verified else
        "DIAGNOSIS_ONLY")
    confidence = "high" if (incident.fix_verified or incident.revert_verified) else "low"

    reduction = ""
    if incident.original_size_bytes and incident.minimized_size_bytes:
        pct = 100.0 * (1 - incident.minimized_size_bytes / incident.original_size_bytes)
        reduction = (f"{incident.minimized_size_bytes} bytes "
                     f"(from {incident.original_size_bytes}, {pct:.1f}% smaller)")
    else:
        reduction = "n/a"

    receipt_rows = "\n".join(
        f"| {r.what} | `{r.command}` | {r.exit_code} | `{r.output_hash[:12]}` "
        f"| `{r.image_digest[:12] or '-'}` | {r.duration_s:.2f}s |"
        for r in receipts
    ) or "| - | - | - | - | - | - |"

    ignored = ("Ignored   : " + "; ".join(injection_hits)
               if injection_hits else "Ignored   : none")

    not_verified_line = ", ".join(not_verified or ["nothing additionally verified"])

    header = (f"Repro Agent report - run {incident.run_id} - "
              f"commit {incident.sha[:12]} - STATUS: {status}   "
              f"(confidence: {confidence})")

    culprit_line = ""
    if incident.culprit_sha:
        culprit_line = (
            f"Culprit    : {incident.culprit_sha[:12]} "
            f'"{incident.meta.get("culprit_subject", "")}" '
            f"(verified: parent passes, culprit fails)"
        )

    fix_line = ""
    if incident.fix_verified and incident.proposed_fix_diff:
        fix_line = f"Proposed fix (verified)  :\n```diff\n{incident.proposed_fix_diff}\n```"
    revert_line = ""
    if incident.revert_verified and incident.culprit_sha:
        revert_line = f"Safe fallback (verified): revert {incident.culprit_sha[:12]}"

    return f"""{header}
Root cause : {incident.root_cause or 'not determined'}
{culprit_line}
Minimal repro : {reduction}   replay: ./capsule-{incident.run_id}/replay.sh
{fix_line}
{revert_line}
NOT verified : {not_verified_line}
Receipts : command | exit code | output hash | image digest | duration
{receipt_rows}
{ignored}
Audit trace: {trace_path or f'traces/run-{incident.run_id}/trace.md'}"""
