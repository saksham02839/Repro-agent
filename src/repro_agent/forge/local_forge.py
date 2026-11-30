"""LocalForge — an offline, file-backed forge (B5.1).

A local bare git repository plus the local CI runner script: every pushed
commit is built and tested, runs are stored with logs and artifacts, and
comments are written to files. This is what judges can run without a GitHub
token, and what the demo uses end to end.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from ..config import REPO_ROOT
from .base import Forge, ForgeRun


class LocalForge(Forge):
    """File-backed forge: bare repo + CI runner + run/comment stores."""

    def __init__(
        self,
        root: Path,
        ci_runner: str | None = None,
        history_script: str | None = None,
        source_dir: str | None = None,
    ) -> None:
        self.root = Path(root)
        self.bare = self.root / "upstream.git"
        self.runs_dir = self.root / "runs"
        self.logs_dir = self.root / "logs"
        self.artifacts_dir = self.root / "artifacts"
        self.comments_dir = self.root / "comments"
        self.work_root = self.root / "work"
        for d in (self.runs_dir, self.logs_dir, self.artifacts_dir,
                  self.comments_dir, self.work_root):
            d.mkdir(parents=True, exist_ok=True)
        self.ci_runner = ci_runner or str(REPO_ROOT / "demo-target" / "scripts" / "ci_runner.sh")
        self.history_script = history_script or str(
            REPO_ROOT / "demo-target" / "scripts" / "make_history.sh"
        )
        self.source_dir = source_dir or str(REPO_ROOT / "demo-target")

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------

    def setup(self) -> str:
        """Create the bare repo from the generated demo history. Returns sha."""
        if not self.bare.exists():
            subprocess.run(["git", "init", "--bare", "-q", str(self.bare)], check=True)
        if not (self.bare / "refs" / "heads" / "main").exists():
            history = self.root / "history" / "miniparse"
            subprocess.run(["sh", self.history_script, str(history)], check=True)
            # Push the generated history (main + tags) into the bare repo.
            subprocess.run(
                ["git", "-C", str(history), "push", "-q", str(self.bare),
                 "main:refs/heads/main", "--tags"],
                check=True,
            )
        return self.sha_of("main")

    def sha_of(self, ref: str) -> str:
        out = subprocess.run(
            ["git", "-C", str(self.bare), "rev-parse", ref],
            capture_output=True, text=True, check=True,
        )
        return out.stdout.strip()

    # ------------------------------------------------------------------
    # Push + CI
    # ------------------------------------------------------------------

    def push_branch(self, branch: str, local_dir: str, ci_jobs: str | None = None,
                    simulate: str = "none") -> str:
        """Push a local git directory as `branch` and run CI on the result."""
        subprocess.run(
            ["git", "-C", local_dir, "push", "-q", str(self.bare),
             f"HEAD:refs/heads/{branch}"],
            check=True,
        )
        sha = subprocess.run(
            ["git", "-C", str(self.bare), "rev-parse", branch],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        self._run_ci(sha, ci_jobs or "test fuzz-smoke", simulate)
        return sha

    def _run_ci(self, sha: str, jobs: str, simulate: str) -> None:
        env = {
            "COMMIT_SHA": sha,
            "REPO_GIT": str(self.bare),
            "WORK_ROOT": str(self.work_root),
            "RUNS_DIR": str(self.runs_dir),
            "LOGS_DIR": str(self.logs_dir),
            "ARTIFACTS_DIR": str(self.artifacts_dir),
            "CI_JOBS": jobs,
            "CI_SIMULATE": simulate,
            "PATH": "/usr/local/bin:/usr/bin:/bin",
        }
        subprocess.run(["sh", self.ci_runner], env=env, check=False)

    # ------------------------------------------------------------------
    # Runs
    # ------------------------------------------------------------------

    def _run_json(self, run_id: str) -> dict:
        return json.loads((self.runs_dir / f"{run_id}.json").read_text(encoding="utf-8"))

    def list_failed_runs(self) -> list[ForgeRun]:
        runs: list[ForgeRun] = []
        for path in sorted(self.runs_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            if data.get("status") in ("fail", "flaky_failed", "infra_failed", "unbuildable"):
                runs.append(ForgeRun(run_id=data["run_id"], sha=data["sha"],
                                     status=data["status"], meta=data))
        runs.sort(key=lambda r: r.run_id, reverse=True)
        return runs

    def run_for_sha(self, sha: str) -> ForgeRun | None:
        path = self.runs_dir / f"ci-{sha}.json"
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return ForgeRun(run_id=data["run_id"], sha=data["sha"],
                        status=data["status"], meta=data)

    def fetch_logs(self, run: ForgeRun) -> str:
        """Concatenate job logs for a run."""
        data = self._run_json(run.run_id)
        logs_dir = Path(data.get("logs_dir", self.logs_dir))
        chunks: list[str] = []
        for log_path in sorted(logs_dir.glob(f"{run.run_id}.*.log")):
            chunks.append(f"===== {log_path.name} =====\n"
                          + log_path.read_text(encoding="utf-8", errors="replace"))
        return "\n".join(chunks)

    def fetch_artifacts(self, run: ForgeRun) -> dict[str, str]:
        data = self._run_json(run.run_id)
        arts_dir = Path(data.get("artifacts_dir", ""))
        out: dict[str, str] = {}
        if arts_dir.is_dir():
            for path in sorted(arts_dir.rglob("*")):
                if path.is_file():
                    out[path.name] = str(path)
        return out

    # ------------------------------------------------------------------
    # Comments / PRs
    # ------------------------------------------------------------------

    def post_comment(self, run: ForgeRun, body: str) -> str:
        """Write the comment to a file (dry-run friendly by design)."""
        path = self.comments_dir / f"{run.run_id}.md"
        path.write_text(body, encoding="utf-8")
        return str(path)

    def open_draft_pr(self, branch: str, title: str, body: str) -> str:
        path = self.comments_dir / f"pr-{branch}.md"
        path.write_text(f"# {title}\n\n{body}\n", encoding="utf-8")
        return str(path)

    # ------------------------------------------------------------------
    # History
    # ------------------------------------------------------------------

    def last_green_sha(self, before_sha: str | None = None) -> str | None:
        """Most recent passing run at or before before_sha (ancestor check)."""
        candidates: list[tuple[str, str]] = []
        for path in self.runs_dir.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            if data.get("status") == "pass":
                candidates.append((data["sha"], data["run_id"]))
        for sha, _ in candidates:
            if before_sha and sha != before_sha:
                ok = subprocess.run(
                    ["git", "-C", str(self.bare), "merge-base", "--is-ancestor",
                     sha, before_sha],
                )
                if ok.returncode != 0:
                    continue
            return sha
        return candidates[0][0] if candidates else None

    def repo_url(self) -> str:
        return str(self.bare)
