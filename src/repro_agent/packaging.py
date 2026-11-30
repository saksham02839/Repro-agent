"""Package the project into repro-agent.zip (B4 make target `package`).

The zip contains the source, tests, traps, demo target, docs, Makefile
and pyproject — everything needed to run on a clean Linux machine.
Generated artifacts (state, demo-run, eval results, __pycache__) are
excluded.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

INCLUDE_DIRS = [
    "src",
    "tests",
    "traps",
    "demo-target",
    "docs",
    "scripts",
]
INCLUDE_FILES = [
    "Makefile",
    "pyproject.toml",
    "requirements.lock",
    "README.md",
    "PROGRESS.md",
    ".env.example",
    ".github/workflows/ci.yml",
]
EXCLUDE_DIR_NAMES = {
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "state", "demo-run", "eval-run", "out", "build", "dist",
    ".venv", "results",
}


def build_zip(root: Path) -> Path:
    """Write repro-agent.zip into root/ and return its path."""
    out = root / "repro-agent.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in INCLUDE_FILES:
            path = root / name
            if path.is_file():
                zf.write(path, name)
        for dir_name in INCLUDE_DIRS:
            base = root / dir_name
            if not base.is_dir():
                continue
            for path in sorted(base.rglob("*")):
                if not path.is_file():
                    continue
                if any(part in EXCLUDE_DIR_NAMES for part in path.parts):
                    continue
                if path.name.endswith((".pyc", ".zip")):
                    continue
                zf.write(path, path.relative_to(root).as_posix())
    return out
