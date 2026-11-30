"""Settings loaded from environment / .env file.

Everything tunable lives here so no other module reads the environment
directly. No secrets are ever hard-coded; API keys are only read here and are
never written into traces, logs or comments.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Repository root (two levels up from this file: src/repro_agent/config.py).
REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Environment-driven configuration. See .env.example for each field."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- LLM -------------------------------------------------------------
    llm_mode: str = "off"  # live | record | replay | off
    llm_provider: str = "anthropic"  # anthropic | openai
    llm_model_fast: str = "claude-3-5-haiku-latest"
    llm_model_strong: str = "claude-3-5-sonnet-latest"
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"

    # --- Forge -----------------------------------------------------------
    forge: str = "local"  # local | github
    github_token: str = ""
    github_repo: str = ""

    # --- Behaviour -------------------------------------------------------
    dry_run: bool = True
    require_approval: bool = False
    sandbox_backend: str = "local"  # docker | local
    sandbox_timeout: int = 120
    repro_runs: int = 5

    # --- Budgets (hard caps per incident) -------------------------------
    budget_max_steps_diagnose: int = 40
    budget_max_oracle_calls: int = 5000
    budget_max_llm_calls: int = 60
    budget_max_tokens: int = 200_000
    budget_max_cost_usd: float = 5.0
    budget_max_wall_clock_sec: int = 1800
    budget_fuzz_seconds: int = 60
    budget_max_log_bytes: int = 2_000_000

    # --- Paths -----------------------------------------------------------
    repo_root: Path = REPO_ROOT

    def state_dir(self) -> Path:
        """Directory for runtime state (SQLite DB, flag files, run dirs)."""
        path = self.repo_root / "state"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @classmethod
    def isolated(cls, repo_root: Path | str | None = None) -> Settings:
        """Build Settings without reading any .env file (test/tooling use)."""
        kwargs: dict = {"repo_root": Path(repo_root) if repo_root else REPO_ROOT}
        return cls(_env_file=None, **kwargs)  # type: ignore[call-arg]

    def audit_log_path(self) -> Path:
        return self.state_dir() / "audit.jsonl"

    def cassettes_dir(self) -> Path:
        path = self.repo_root / "llm_cassettes"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def traces_dir(self) -> Path:
        path = self.repo_root / "traces"
        path.mkdir(parents=True, exist_ok=True)
        return path


@lru_cache
def get_settings() -> Settings:
    return Settings()
