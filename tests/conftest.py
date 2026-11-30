"""Shared pytest fixtures and helpers."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from repro_agent.config import Settings  # noqa: E402
from repro_agent.store import Store  # noqa: E402


@pytest.fixture
def settings(tmp_path) -> Settings:
    """Settings pointed at a per-test temp repo root (no .env interference)."""
    return Settings(_env_file=None, repo_root=tmp_path, dry_run=True)


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "test.db")
    yield s
    s.close()


@pytest.fixture
def workdir(tmp_path):
    path = tmp_path / "ws"
    path.mkdir()
    return path
