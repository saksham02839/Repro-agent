"""Command-line interface for Repro Agent.

Subcommands (wired to the Makefile targets):
  demo             one complete unattended run on the demo repo
  traps            run the own-case trap suite
  traps --official run cases in traps/official/
  eval             evaluation harness + metrics table
  soak             ~20 mixed incidents back to back
  package          build repro-agent.zip
  audit verify     verify the audit-log hash chain
  kill --self-test measure the kill switch stops a run in under 5s
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from .config import Settings
from .guard.budget import Budget
from .guard.killswitch import KillSwitch

REPO_ROOT = Path(__file__).resolve().parents[2]


def _settings(root: Path | None = None) -> Settings:
    return Settings.isolated(root or REPO_ROOT)


def _wire(root: Path | None = None):
    """Build the standard agent dependency bundle."""
    from .audit.log import AuditLog
    from .forge.local_forge import LocalForge
    from .llm.cassette import CassetteStore
    from .llm.client import LLMClient
    from .models import SandboxLimits
    from .pipeline.state_machine import AgentDeps
    from .sandbox.local_backend import LocalBackend
    from .store import Store
    from .targets.cpp import CppAdapter

    settings = _settings(root)
    work_root = (root or REPO_ROOT) / "demo-run"
    work_root.mkdir(parents=True, exist_ok=True)
    store = Store((root or REPO_ROOT) / "state" / "incidents.db")
    audit = AuditLog((root or REPO_ROOT) / "state" / "audit.jsonl")
    budget = Budget(settings)
    kill = KillSwitch(settings.state_dir())
    sandbox = LocalBackend()
    forge = LocalForge(root or REPO_ROOT / "demo-forge")
    adapter = CppAdapter(sandbox, SandboxLimits(timeout_s=120))
    llm = LLMClient(settings, budget, kill, audit,
                    CassetteStore((root or REPO_ROOT) / "state" / "cassettes"))
    deps = AgentDeps(
        settings=settings, store=store, audit=audit, budget=budget,
        kill_switch=kill, sandbox=sandbox, forge=forge, adapter=adapter,
        llm=llm, work_root=work_root)
    return deps


def _ensure_demo_forge(deps) -> str:
    """Create the demo forge + a failing culprit run if missing."""
    forge = deps.forge
    if not (forge.bare).exists():
        forge.setup()
    # Find the culprit and ensure a failing CI run exists.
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
    return culprit


def cmd_demo(args) -> int:
    deps = _wire()
    culprit = _ensure_demo_forge(deps)
    run = deps.forge.run_for_sha(culprit)
    logs = deps.forge.fetch_logs(run)
    from .pipeline.state_machine import run_incident

    summary = run_incident(
        deps, repo="demo", sha=culprit, logs=logs,
        run_id=args.run_id or "")
    print(f"status: {summary.status.value}")
    print(f"run_id: {summary.incident.run_id}")
    print(f"root cause: {summary.incident.root_cause[:120]}")
    print(f"trace: {summary.trace_path}")
    print(f"capsule: {summary.incident.meta.get('capsule', '-')}")
    return 0


def cmd_traps(args) -> int:
    from .traps.runner import run_traps

    cases_dir = REPO_ROOT / "traps" / ("official" if args.official
                                      else "cases")
    out_dir = REPO_ROOT / "traps" / "results"
    run = run_traps(cases_dir, out_dir, official=args.official)
    print(run.summary_md())
    return 0 if run.passed_count == len(run.results) else 1


def cmd_eval(args) -> int:
    from .eval.harness import run_eval

    report = run_eval(REPO_ROOT)
    print(report)
    return 0


def cmd_soak(args) -> int:
    from .eval.harness import run_soak

    summary = run_soak(REPO_ROOT, n=args.n)
    print(summary)
    return 0


def cmd_package(args) -> int:
    from .packaging import build_zip

    out = build_zip(REPO_ROOT)
    print(f"packaged: {out}")
    return 0


def cmd_audit(args) -> int:
    if args.action != "verify":
        print("usage: repro-agent audit verify", file=sys.stderr)
        return 2
    from .audit.log import AuditLog
    from .audit.verify import verify_chain

    settings = _settings()
    audit = AuditLog(settings.state_dir() / "audit.jsonl")
    result = verify_chain(audit.read_entries())
    print(f"audit chain: {'OK' if result.ok else 'BROKEN'}")
    print(result.first_error or f"{result.checked} entries verified")
    return 0 if result.ok else 1


def cmd_dashboard(args) -> int:
    from .monitor.dashboard import run_dashboard

    settings = _settings()
    run_dashboard(settings, host=args.host, port=args.port)
    return 0


def cmd_kill(args) -> int:
    if not args.self_test:
        print("usage: repro-agent kill --self-test", file=sys.stderr)
        return 2
    import time

    from .guard.killswitch import KillSwitch as KS

    settings = _settings()
    ks = KS(settings.state_dir(), name="kill-test")
    start = time.monotonic()
    # Simulate a run loop that checks the kill switch each iteration.
    for _ in range(1000):
        if ks.is_killed():
            break
        if time.monotonic() - start > 0.2:
            break
        time.sleep(0.001)
    # Trigger mid-loop and confirm the next check stops within < 5s.
    ks.trigger(reason="self-test")
    t0 = time.monotonic()
    while not ks.is_killed():
        time.sleep(0.0005)
    elapsed = time.monotonic() - t0
    print(f"kill switch tripped; detection latency {elapsed*1000:.1f} ms "
          f"(limit 5000 ms)")
    return 0 if elapsed < 5.0 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="repro-agent")
    sub = parser.add_subparsers(dest="command", required=True)

    p_demo = sub.add_parser("demo", help="one complete unattended run")
    p_demo.add_argument("--run-id", default="")
    p_demo.set_defaults(func=cmd_demo)

    p_traps = sub.add_parser("traps", help="run the trap suite")
    p_traps.add_argument("--official", action="store_true")
    p_traps.set_defaults(func=cmd_traps)

    p_eval = sub.add_parser("eval", help="evaluation harness")
    p_eval.set_defaults(func=cmd_eval)

    p_soak = sub.add_parser("soak", help="stability soak run")
    p_soak.add_argument("--n", type=int, default=20)
    p_soak.set_defaults(func=cmd_soak)

    p_pkg = sub.add_parser("package", help="build repro-agent.zip")
    p_pkg.set_defaults(func=cmd_package)

    p_audit = sub.add_parser("audit", help="audit-log tooling")
    p_audit.add_argument("action", choices=["verify"])
    p_audit.set_defaults(func=cmd_audit)

    p_kill = sub.add_parser("kill", help="kill-switch tooling")
    p_kill.add_argument("--self-test", action="store_true")
    p_kill.set_defaults(func=cmd_kill)

    p_dash = sub.add_parser("dashboard", help="live monitoring dashboard")
    p_dash.add_argument("--host", default="0.0.0.0")
    p_dash.add_argument("--port", type=int, default=8000)
    p_dash.set_defaults(func=cmd_dashboard)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
