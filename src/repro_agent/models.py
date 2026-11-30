"""Typed schemas shared across the pipeline.

Small, explicit pydantic models: every structured value the LLM produces or
every record the pipeline stores is validated against one of these.
"""

from __future__ import annotations

import enum
import hashlib
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class Classification(enum.StrEnum):
    """Triage classes for a failure."""

    BUILD_ERROR = "build_error"
    TEST_FAILURE = "test_failure"
    SANITIZER_CRASH = "sanitizer_crash"
    TIMEOUT = "timeout"
    FLAKY = "flaky"
    INFRA = "infra"
    UNKNOWN = "unknown"


class IncidentStatus(enum.StrEnum):
    """Pipeline states. Each is checkpointed in the store so runs resume."""

    PENDING = "pending"
    TRIAGED = "triaged"
    REPRODUCED = "reproduced"
    MINIMIZED = "minimized"
    BISECTED = "bisected"
    DIAGNOSED = "diagnosed"
    FIX_VERIFIED = "fix_verified"
    REVERT_VERIFIED = "revert_verified"
    DIAGNOSIS_ONLY = "diagnosis_only"
    ABSTAINED = "abstained"
    KILLED = "killed"
    FAILED = "failed"


class PipelineState(enum.StrEnum):
    """The agent state machine's phases (B5.1)."""

    WATCH = "watch"
    TRIAGE = "triage"
    REPRODUCE = "reproduce"
    MINIMIZE = "minimize"
    BISECT = "bisect"
    DIAGNOSE = "diagnose"
    FIX_VERIFY = "fix_verify"
    REPORT = "report"
    CLOSE = "close"


# Statuses that terminate an incident.
TERMINAL_STATUSES = {
    IncidentStatus.FIX_VERIFIED,
    IncidentStatus.REVERT_VERIFIED,
    IncidentStatus.DIAGNOSIS_ONLY,
    IncidentStatus.ABSTAINED,
    IncidentStatus.KILLED,
    IncidentStatus.FAILED,
}


# ---------------------------------------------------------------------------
# Sandbox / run results
# ---------------------------------------------------------------------------


class RunResult(BaseModel):
    """Outcome of one command executed inside a sandbox."""

    command: list[str]
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    duration_s: float = 0.0
    timed_out: bool = False
    image_digest: str = ""  # set by the docker backend
    output_hash: str = ""  # hash of stdout+stderr, for receipts

    def model_post_init(self, __context: Any) -> None:
        if not self.output_hash:
            combined = (self.stdout or "") + "\n" + (self.stderr or "")
            self.output_hash = sha256_text(combined)


class SandboxLimits(BaseModel):
    """Resource caps applied to one sandboxed run."""

    timeout_s: int = 120
    max_output_bytes: int = 1_000_000
    memory_mb: int = 1024
    cpus: float = 2.0
    max_pids: int = 256


# ---------------------------------------------------------------------------
# Failure / quarantine
# ---------------------------------------------------------------------------


class FailureRecord(BaseModel):
    """Structured, quarantined view of raw failure text (B7.4).

    The privileged planner only ever sees these fields plus short labelled
    quotes — never raw logs.
    """

    error_type: str = "unknown"
    frames: list[str] = Field(default_factory=list)  # top non-runtime frames
    file_paths: list[str] = Field(default_factory=list)
    test_names: list[str] = Field(default_factory=list)
    sanitizer: str = ""  # ASan | UBSan | TSan | ...
    excerpt: str = ""  # short, labelled quote for context only
    raw_chars: int = 0  # size of the original input, for budget accounting


class CrashSignature(BaseModel):
    """Normalized crash fingerprint: error class + top non-runtime frames.

    Addresses and run-specific noise are stripped so that a crash caused by
    the same defect in different runs matches.
    """

    error_class: str
    frames: list[str] = Field(default_factory=list)

    def normalized(self) -> str:
        return f"{self.error_class}|" + "|".join(self.frames)

    def matches(self, other: CrashSignature) -> bool:
        return self.normalized() == other.normalized()


# ---------------------------------------------------------------------------
# Incident
# ---------------------------------------------------------------------------


class Incident(BaseModel):
    """One failed CI run being worked on. Deduplicated by (repo, run_id, sha)."""

    run_id: str
    repo: str
    sha: str
    created_at: str = Field(default_factory=utcnow)
    finished_at: str = ""
    state: PipelineState = PipelineState.WATCH
    status: IncidentStatus = IncidentStatus.PENDING
    classification: Classification | None = None
    confidence: float = 0.0
    failure_type: str = ""
    log_excerpt: str = ""
    last_green_sha: str | None = None
    culprit_sha: str | None = None
    signature: CrashSignature | None = None
    minimized_repro_path: str | None = None
    original_size_bytes: int = 0
    minimized_size_bytes: int = 0
    root_cause: str = ""
    root_cause_location: str = ""
    proposed_fix_diff: str = ""
    revert_verified: bool = False
    fix_verified: bool = False
    abstain_reason: str = ""
    report: str = ""
    comment_idempotency_key: str = ""
    comment_posted: bool = False
    llm_mode_used: str = ""
    error: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)

    def idempotency_key(self, report_version: str = "1") -> str:
        """Key that guarantees a report comment is never posted twice (B5.8)."""
        base = f"{self.run_id}|{self.sha}|{report_version}"
        return sha256_text(base)


class ApprovalRequest(BaseModel):
    """An action parked in the approval queue. Default timeout is deny."""

    id: str
    incident_run_id: str
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    requested_at: str = Field(default_factory=utcnow)
    status: str = "pending"  # pending | approved | denied | timed_out
    decision_at: str = ""
    decided_by: str = ""
    reason: str = ""


class Checkpoint(BaseModel):
    """Resume point for an incident (phase + serialised phase state)."""

    run_id: str
    phase: str
    state: dict[str, Any] = Field(default_factory=dict)
    updated_at: str = Field(default_factory=utcnow)


# ---------------------------------------------------------------------------
# LLM structured outputs
# ---------------------------------------------------------------------------


class TriageOutput(BaseModel):
    """Structured triage result (pydantic-validated, retry once then abstain)."""

    classification: Classification
    confidence: float
    reason: str = ""
    needs_llm: bool = False


class DiagnosisOutput(BaseModel):
    """Structured diagnosis from the strong model."""

    root_cause: str
    location: str = ""  # file:line when known
    confidence: float
    evidence: list[str] = Field(default_factory=list)


class FixProposal(BaseModel):
    """Proposed patch from the model; always verified before use (B5.7)."""

    diff: str
    explanation: str = ""


# ---------------------------------------------------------------------------
# Report / capsule
# ---------------------------------------------------------------------------


class Receipt(BaseModel):
    """One verification row in the report: command | exit | hash | digest | time."""

    what: str
    command: str
    exit_code: int
    output_hash: str = ""
    image_digest: str = ""
    duration_s: float = 0.0


class CapsuleManifest(BaseModel):
    """Metadata for a bug capsule (B6)."""

    run_id: str
    failing_sha: str
    last_green_sha: str | None = None
    build_identity: dict[str, Any] = Field(default_factory=dict)
    seed_corpus: list[str] = Field(default_factory=list)
    signature: CrashSignature | None = None
    constraints: dict[str, Any] = Field(default_factory=dict)
    replay_command: str = ""
