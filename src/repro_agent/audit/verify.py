"""Audit log verification (B7.9).

Recomputes the hash chain from the first entry and reports the first broken
link. Used by `repro-agent audit verify` and by tests (edit a line, expect
detection).
"""

from __future__ import annotations

from dataclasses import dataclass

from .log import GENESIS_HASH, _compute_hash


@dataclass
class VerifyResult:
    ok: bool
    checked: int
    first_error: str = ""


def verify_chain(entries: list[dict]) -> VerifyResult:
    """Verify a list of log entries. Returns ok=False on the first mismatch."""
    prev = GENESIS_HASH
    for index, entry in enumerate(entries):
        # The hash is computed over the whole entry body (which still carries
        # prev_hash) plus the expected previous hash.
        body = {k: v for k, v in entry.items() if k != "hash"}
        expected_prev = body.get("prev_hash", GENESIS_HASH)
        if expected_prev != prev:
            return VerifyResult(False, index, f"entry {index}: prev_hash mismatch")
        expected_hash = _compute_hash(body, prev)
        if entry.get("hash") != expected_hash:
            return VerifyResult(False, index, f"entry {index}: hash mismatch")
        prev = expected_hash
    return VerifyResult(True, len(entries))
