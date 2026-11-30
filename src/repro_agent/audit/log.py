"""Append-only hash-chained audit log (B7.9).

Every entry: ts, run_id, phase, actor, event, tool, redacted args, result
summary, policy decision, tokens, cost, prev_hash, hash. The chain makes any
tampering detectable: recompute the chain from any point and compare hashes.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..models import sha256_text, utcnow

GENESIS_HASH = "0" * 64


def _compute_hash(entry_body: dict, prev_hash: str) -> str:
    payload = json.dumps({"entry": entry_body, "prev_hash": prev_hash}, sort_keys=True)
    return sha256_text(payload)


class AuditLog:
    """Append-only JSONL log with a sha256 hash chain."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._last_hash = self._read_last_hash()

    def _read_last_hash(self) -> str:
        if not self.path.exists():
            return GENESIS_HASH
        last = None
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    last = json.loads(line)
        return last.get("hash", GENESIS_HASH) if last else GENESIS_HASH

    def append(
        self,
        *,
        run_id: str,
        phase: str,
        actor: str,
        event: str,
        tool: str = "",
        args: dict | None = None,
        result_summary: str = "",
        decision: str = "",
        tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> dict:
        """Append one entry and return it (with hash)."""
        body = {
            "ts": utcnow(),
            "run_id": run_id,
            "phase": phase,
            "actor": actor,
            "event": event,
            "tool": tool,
            "args": args or {},
            "result_summary": result_summary,
            "decision": decision,
            "tokens": tokens,
            "cost_usd": cost_usd,
            "prev_hash": self._last_hash,
        }
        entry_hash = _compute_hash(body, self._last_hash)
        body["hash"] = entry_hash
        self._last_hash = entry_hash
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(body, sort_keys=True) + "\n")
        return body

    def read_entries(self) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
        return out
