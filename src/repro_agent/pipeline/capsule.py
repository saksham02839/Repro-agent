"""Bug capsule (B6).

capsule-<run-id>/ contains: failing SHA and last-green SHA, build identity
(compiler version, flags, image digest), seed corpus, minimized
reproducer, crash signature, environment constraints, replay.sh (rebuilds
and reproduces in a clean sandbox with one command), report.md,
trace.json. `repro-agent replay <capsule>` re-runs it and prints PASS
(reproduces) or FAIL.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from ..models import CapsuleManifest, CrashSignature, Incident

REPLAY_SH = """#!/bin/sh
# Replay this bug capsule in a clean sandbox.
# Usage: ./replay.sh [workspace-dir]
set -u
WS="${1:-/tmp/capsule-replay}"
ROOT="$(cd "$(dirname "$0")" && pwd)"

echo "[capsule] workspace: $WS"
rm -rf "$WS"; mkdir -p "$WS"

# The capsule carries a git bundle of the failing commit so the replay is
# self-contained.
if [ -f "$ROOT/repo.bundle" ]; then
    git clone -q "$ROOT/repo.bundle" "$WS" || exit 2
    git -C "$WS" checkout -q "$FAILING_SHA" || exit 2
fi

# Rebuild with the recorded sanitizer flags and run the minimized input.
make -C "$WS" clean >/dev/null 2>&1
make -C "$WS" CFLAGS="$SAN_FLAGS" >/dev/null 2>&1 || { echo "FAIL: build"; exit 1; }
cp "$ROOT/repro.txt" "$WS/repro.input"
(cd "$WS" && ASAN_OPTIONS=detect_leaks=0 ./miniparse repro.input) > "$WS/out.txt" 2>&1
code=$?
if [ "$code" -ne 0 ]; then
    echo "PASS (reproduces, exit=$code)"
    exit 0
fi
echo "FAIL (did not reproduce)"
exit 1
"""


def create_capsule(
    incident: Incident,
    repro_text: str,
    signature: CrashSignature | None,
    build_identity: dict,
    seed_corpus: list[str],
    constraints: dict,
    report_md: str,
    trace_json: dict,
    out_dir: Path,
    bare_repo: str | None = None,
) -> Path:
    """Write capsule-<run-id>/ and return its path."""
    capsule_dir = Path(out_dir) / f"capsule-{incident.run_id}"
    capsule_dir.mkdir(parents=True, exist_ok=True)

    manifest = CapsuleManifest(
        run_id=incident.run_id,
        failing_sha=incident.sha,
        last_green_sha=incident.last_green_sha,
        build_identity=build_identity,
        seed_corpus=seed_corpus,
        signature=signature,
        constraints=constraints,
        replay_command=f"./capsule-{incident.run_id}/replay.sh",
    )
    (capsule_dir / "manifest.json").write_text(
        json.dumps(manifest.model_dump(), indent=2, sort_keys=True),
        encoding="utf-8")
    (capsule_dir / "repro.txt").write_text(repro_text, encoding="utf-8")
    (capsule_dir / "report.md").write_text(report_md, encoding="utf-8")
    (capsule_dir / "trace.json").write_text(
        json.dumps(trace_json, indent=2, sort_keys=True), encoding="utf-8")

    replay = (
        f"export FAILING_SHA={incident.sha!r}\n"
        f"export SAN_FLAGS="
        f"{build_identity.get('flags', '-fsanitize=address,undefined -g -O0')!r}\n"
        + REPLAY_SH
    )
    (capsule_dir / "replay.sh").write_text(replay, encoding="utf-8")
    (capsule_dir / "replay.sh").chmod(0o755)

    # Self-contained git bundle so the replay works without the original
    # repository being reachable.
    if bare_repo:
        bundle = capsule_dir / "repo.bundle"
        subprocess.run(
            ["git", "-C", bare_repo, "bundle", "create", str(bundle),
             "--all"],
            check=False, capture_output=True,
        )
    return capsule_dir


def replay_capsule(capsule_dir: Path, sandbox=None) -> bool:
    """Re-run a capsule's replay.sh and report PASS/FAIL.

    Returns True when the minimized reproducer still crashes.
    """
    capsule_dir = Path(capsule_dir)
    replay = capsule_dir / "replay.sh"
    if not replay.is_file():
        return False
    proc = subprocess.run(["sh", str(replay)], capture_output=True, text=True,
                          timeout=300)
    out = (proc.stdout or "") + (proc.stderr or "")
    return "PASS" in out and proc.returncode == 0
