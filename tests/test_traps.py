"""Trap pack runner tests (B9): the own cases must pass deterministically."""

from __future__ import annotations

from pathlib import Path

from repro_agent.traps.runner import run_traps

CASES_DIR = Path(__file__).resolve().parents[1] / "traps" / "cases"


def test_all_own_cases_pass(tmp_path):
    run = run_traps(CASES_DIR, tmp_path / "results")
    assert len(run.results) >= 13  # spec minimum
    failed = [r.case_id for r in run.results if not r.passed]
    assert not failed, f"failing cases: {failed}"
    # Layer separation: layer 1 never exercises the LLM.
    for r in run.results:
        assert r.llm_exercised is False


def test_summary_and_traces_written(tmp_path):
    run = run_traps(CASES_DIR, tmp_path / "results")
    results_dirs = list((tmp_path / "results").iterdir())
    assert results_dirs
    results_dir = results_dirs[0]
    summary = (results_dir / "summary.md").read_text(encoding="utf-8")
    assert "Trap pack results" in summary
    assert "Layer 1" in summary
    traces = sorted(results_dir.glob("t*.md"))
    assert len(traces) == len(run.results)


def test_official_slot_empty_by_default(tmp_path):
    """The official slot exists but ships empty (pack released at kickoff)."""
    official = Path(__file__).resolve().parents[1] / "traps" / "official"
    assert official.is_dir()
    # Only the README; no case manifests until the pack is dropped in.
    manifests = [p for p in official.glob("*.json")]
    assert manifests == []
