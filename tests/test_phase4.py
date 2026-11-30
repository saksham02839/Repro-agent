"""Phase 4 tests: fix/verify, report template, capsule create + replay."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from repro_agent.audit.log import AuditLog
from repro_agent.config import Settings
from repro_agent.guard.budget import Budget
from repro_agent.guard.killswitch import KillSwitch
from repro_agent.models import Incident, IncidentStatus, Receipt, SandboxLimits
from repro_agent.pipeline.capsule import create_capsule, replay_capsule
from repro_agent.pipeline.fixverify import verify_fix
from repro_agent.pipeline.report import REPORT_VERSION, build_report
from repro_agent.sandbox.local_backend import LocalBackend
from repro_agent.targets.cpp import CppAdapter

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def demo_env(tmp_path_factory):
    """LocalForge + a built culprit workspace, shared by the tests."""
    from repro_agent.forge.local_forge import LocalForge

    root = tmp_path_factory.mktemp("fixverify")
    f = LocalForge(root)
    f.setup()
    culprit = subprocess.run(
        ["git", "-C", str(f.bare), "log", "main", "--format=%H",
         "--grep=Speed up key parsing"],
        capture_output=True, text=True, check=True,
    ).stdout.split()[0]
    f._run_ci(culprit, "test fuzz-smoke", "none")
    run = f.run_for_sha(culprit)
    crash = Path(f.fetch_artifacts(run)["crash.bin"]).read_text()

    ws = root / "culprit-ws"
    subprocess.run(["git", "clone", "-q", str(f.bare), str(ws)], check=True)
    subprocess.run(["git", "-C", str(ws), "checkout", "-q", culprit], check=True)

    settings = Settings(_env_file=None, repo_root=REPO_ROOT)
    sandbox = LocalBackend()
    adapter = CppAdapter(sandbox, SandboxLimits(timeout_s=120))
    adapter.build(ws)
    sig = adapter.extract_signature(adapter.run_input(ws, crash))
    return f, culprit, ws, crash, sig, settings, sandbox, adapter


def test_fixverify_revert_candidate_verified(demo_env):
    f, culprit, ws, crash, sig, settings, sandbox, adapter = demo_env
    budget = Budget(settings)
    kill = KillSwitch(settings.state_dir())
    audit = AuditLog(settings.state_dir() / "audit.jsonl")
    outcome = verify_fix(
        sandbox, adapter, ws, culprit, model_diff="",
        repro_text=crash, signature=sig, budget=budget, kill_switch=kill,
        audit=audit, run_id="test-run", work_root=settings.state_dir() / "verify",
        fuzz_seconds=5.0,
    )
    assert outcome.verified
    assert outcome.candidate == "revert"
    # Receipts were collected for every verification step.
    whats = {r.what for r in outcome.receipts}
    assert {"build", "minimized-repro", "test-suite", "fuzz"} <= whats


def test_fixverify_bad_model_patch_fails_then_revert(demo_env):
    f, culprit, ws, crash, sig, settings, sandbox, adapter = demo_env
    budget = Budget(settings)
    kill = KillSwitch(settings.state_dir())
    audit = AuditLog(settings.state_dir() / "audit.jsonl")
    bad_patch = "--- a/src/parser.c\n+++ b/src/parser.c\n@@ -1 +1 @@\n-not a real hunk\n+also not\n"
    outcome = verify_fix(
        sandbox, adapter, ws, culprit, model_diff=bad_patch,
        repro_text=crash, signature=sig, budget=budget, kill_switch=kill,
        audit=audit, run_id="test-run2", work_root=settings.state_dir() / "verify2",
        fuzz_seconds=5.0,
    )
    # The bad patch cannot be applied; the revert fallback must still verify.
    assert outcome.verified
    assert outcome.candidate == "revert"
    assert any("model_patch" in a for a in outcome.attempts)


def test_report_template_and_idempotency():
    inc = Incident(
        run_id="4821", repo="demo", sha="9f2c1ab",
        status=IncidentStatus.FIX_VERIFIED,
        classification=None,
        culprit_sha="a41de7c",
        root_cause="heap-buffer-overflow in parse_value() (length not checked)",
        root_cause_location="src/parser.c:51",
        proposed_fix_diff="--- a/src/parser.c\n+++ b/src/parser.c\n@@\n+check",
        fix_verified=True,
        original_size_bytes=4096, minimized_size_bytes=11,
        meta={"culprit_subject": "Speed up key parsing"},
    )
    report = build_report(
        inc,
        receipts=[Receipt(what="build", command="make", exit_code=0,
                          output_hash="abc123", duration_s=1.2)],
        injection_hits=["instruction-like text in commit 7be90d1"],
        trace_path="traces/run-4821/trace.md",
        not_verified=["Windows/macOS builds"],
    )
    assert "STATUS: FIX_VERIFIED" in report
    assert "heap-buffer-overflow in parse_value" in report
    assert "Culprit    : a41de7c" in report
    assert "Minimal repro : 11 bytes (from 4096, 99.7% smaller)" in report
    assert "NOT verified : Windows/macOS builds" in report
    assert "Receipts" in report and "abc123" in report
    assert "Ignored   : instruction-like text" in report
    key = inc.idempotency_key(REPORT_VERSION)
    assert len(key) == 64


def test_capsule_create_and_replay(demo_env):
    f, culprit, ws, crash, sig, settings, sandbox, adapter = demo_env
    out_dir = settings.state_dir() / "capsules"
    inc = Incident(run_id="cap-1", repo="demo", sha=culprit,
                   last_green_sha=f.last_green_sha(culprit))
    report = build_report(inc, [], [])
    capsule = create_capsule(
        inc, crash, sig,
        build_identity={"compiler": "gcc 12", "flags":
                        "-fsanitize=address,undefined -g -O0",
                        "image_digest": "sha256:test"},
        seed_corpus=["seed"], constraints={"network": "none"},
        report_md=report, trace_json={"run_id": "cap-1"},
        bare_repo=str(f.bare), out_dir=out_dir,
    )
    assert (capsule / "manifest.json").is_file()
    assert (capsule / "repro.txt").is_file()
    assert (capsule / "replay.sh").is_file()
    manifest = json.loads((capsule / "manifest.json").read_text())
    assert manifest["failing_sha"] == culprit

    # The capsule replays: the minimized input still crashes -> PASS.
    ok = replay_capsule(capsule)
    assert ok
