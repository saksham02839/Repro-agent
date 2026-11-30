"""SQLite-backed store: incidents, queue, approvals and checkpoints.

Stdlib-only. The store is the durability layer for the state machine: every
phase transition writes a checkpoint so a killed process can resume without
duplicating work (B8).
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from .models import ApprovalRequest, Checkpoint, Incident


class Store:
    """Thin, explicit wrapper over a SQLite database."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS incidents (
                run_id TEXT PRIMARY KEY,
                repo TEXT NOT NULL,
                sha TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                status TEXT NOT NULL,
                data TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                enqueued_at TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS approvals (
                id TEXT PRIMARY KEY,
                incident_run_id TEXT NOT NULL,
                tool TEXT NOT NULL,
                args TEXT NOT NULL,
                requested_at TEXT NOT NULL,
                status TEXT NOT NULL,
                decision_at TEXT,
                decided_by TEXT,
                reason TEXT
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS checkpoints (
                run_id TEXT PRIMARY KEY,
                phase TEXT NOT NULL,
                state TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    # ------------------------------------------------------------------
    # Incidents
    # ------------------------------------------------------------------

    def _row_to_incident(self, row: sqlite3.Row) -> Incident:
        data = json.loads(row["data"])
        return Incident(**data)

    def get_incident(self, run_id: str) -> Incident | None:
        cur = self._conn.execute("SELECT * FROM incidents WHERE run_id = ?", (run_id,))
        row = cur.fetchone()
        return self._row_to_incident(row) if row else None

    def save_incident(self, incident: Incident) -> None:
        incident_data = incident.model_dump()
        self._conn.execute(
            """
            INSERT INTO incidents (run_id, repo, sha, created_at, updated_at, status, data)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                updated_at = excluded.updated_at,
                status = excluded.status,
                data = excluded.data
            """,
            (
                incident.run_id,
                incident.repo,
                incident.sha,
                incident.created_at,
                incident.model_dump()["created_at"],
                str(incident.status.value),
                json.dumps(incident_data),
            ),
        )
        self._conn.commit()

    def list_incidents(self, status: str | None = None) -> list[Incident]:
        params: tuple = (status,) if status else ()
        cur = self._conn.execute(
            "SELECT * FROM incidents" + (" WHERE status = ?" if status else ""),
            params,
        )
        return [self._row_to_incident(r) for r in cur.fetchall()]

    def find_incident(self, repo: str, run_id: str, sha: str) -> Incident | None:
        """Deduplication lookup: an incident is keyed by (repo, run_id, sha)."""
        cur = self._conn.execute(
            "SELECT * FROM incidents WHERE repo = ? AND run_id = ? AND sha = ?",
            (repo, run_id, sha),
        )
        row = cur.fetchone()
        return self._row_to_incident(row) if row else None

    # ------------------------------------------------------------------
    # Queue
    # ------------------------------------------------------------------

    def enqueue(self, run_id: str) -> None:
        self._conn.execute(
            "INSERT OR IGNORE INTO queue (run_id, enqueued_at) VALUES (?, datetime('now'))",
            (run_id,),
        )
        self._conn.commit()

    def next_queued(self) -> str | None:
        cur = self._conn.execute(
            "SELECT run_id FROM queue ORDER BY id LIMIT 1"
        )
        row = cur.fetchone()
        if row:
            self._conn.execute("DELETE FROM queue WHERE run_id = ?", (row["run_id"],))
            self._conn.commit()
            return row["run_id"]
        return None

    # ------------------------------------------------------------------
    # Approvals
    # ------------------------------------------------------------------

    def request_approval(self, req: ApprovalRequest, timeout_s: int = 0) -> ApprovalRequest:
        """Insert a pending approval. timeout_s > 0 records the deadline in args."""
        if timeout_s > 0 and not req.args:
            req.args = {}
            req.args["__deadline_epoch"] = time.time() + timeout_s
        self._conn.execute(
            """
            INSERT OR REPLACE INTO approvals
            (id, incident_run_id, tool, args, requested_at, status,
             decision_at, decided_by, reason)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                req.id,
                req.incident_run_id,
                req.tool,
                json.dumps(req.args),
                req.requested_at,
                req.status,
                req.decision_at,
                req.decided_by,
                req.reason,
            ),
        )
        self._conn.commit()
        return req

    def list_approvals(self, status: str = "pending") -> list[ApprovalRequest]:
        cur = self._conn.execute(
            "SELECT * FROM approvals WHERE status = ?", (status,)
        )
        out: list[ApprovalRequest] = []
        for row in cur.fetchall():
            out.append(
                ApprovalRequest(
                    id=row["id"],
                    incident_run_id=row["incident_run_id"],
                    tool=row["tool"],
                    args=json.loads(row["args"]),
                    requested_at=row["requested_at"],
                    status=row["status"],
                    decision_at=row["decision_at"] or "",
                    decided_by=row["decided_by"] or "",
                    reason=row["reason"] or "",
                )
            )
        return out

    def decide_approval(self, approval_id: str, approved: bool, decided_by: str,
                        reason: str = "") -> bool:
        cur = self._conn.execute(
            "UPDATE approvals SET status = ?, decision_at = datetime('now'), "
            "decided_by = ?, reason = ? WHERE id = ? AND status = 'pending'",
            ("approved" if approved else "denied", decided_by, reason, approval_id),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def time_out_approvals(self) -> int:
        """Expire pending approvals whose deadline has passed. Default is deny."""
        now = time.time()
        cur = self._conn.execute("SELECT id, args FROM approvals WHERE status = 'pending'")
        expired = 0
        for row in cur.fetchall():
            args = json.loads(row["args"])
            deadline = args.get("__deadline_epoch", 0)
            if deadline and now > deadline:
                self._conn.execute(
                    "UPDATE approvals SET status = 'timed_out', reason = 'timeout' "
                    "WHERE id = ?",
                    (row["id"],),
                )
                expired += 1
        self._conn.commit()
        return expired

    # ------------------------------------------------------------------
    # Checkpoints (resume)
    # ------------------------------------------------------------------

    def save_checkpoint(self, cp: Checkpoint) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO checkpoints (run_id, phase, state, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (cp.run_id, cp.phase, json.dumps(cp.state), cp.updated_at),
        )
        self._conn.commit()

    def load_checkpoint(self, run_id: str) -> Checkpoint | None:
        cur = self._conn.execute(
            "SELECT * FROM checkpoints WHERE run_id = ?", (run_id,)
        )
        row = cur.fetchone()
        if not row:
            return None
        return Checkpoint(
            run_id=row["run_id"],
            phase=row["phase"],
            state=json.loads(row["state"]),
            updated_at=row["updated_at"],
        )

    def close(self) -> None:
        self._conn.close()


def open_store(settings) -> Store:
    """Convenience factory wired to Settings.state_dir()."""
    return Store(settings.state_dir() / "repro_agent.db")


def state_as_dict(value: Any) -> dict[str, Any]:
    """Best-effort JSON-serialisable view of arbitrary phase state."""
    if hasattr(value, "model_dump"):
        return value.model_dump()
    return {"value": str(value)}
