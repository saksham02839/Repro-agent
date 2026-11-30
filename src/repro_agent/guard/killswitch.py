"""Kill switch (B7.8).

Four channels: the `repro-agent kill` CLI, a KILL flag file, the dashboard
POST /api/kill, and SIGINT/SIGTERM. The flag is a single-byte file checked
before every tool call and every LLM call; checking it is cheap and cannot be
disabled through any tool (there is no tool that touches this module).

A supervisor (orchestrator) removes all sandbox containers/processes and
marks the incident KILLED when the switch fires.
"""

from __future__ import annotations

import contextlib
import signal
import threading
import time
from pathlib import Path


class KillSwitch:
    """File-based kill flag plus an in-process flag for signal handlers."""

    FLAG_NAME = "KILL"

    def __init__(self, state_dir: Path, name: str = "agent") -> None:
        self.state_dir = Path(state_dir)
        self.flag_path = self.state_dir / f".{name}.{self.FLAG_NAME}"
        self._lock = threading.Lock()
        self._in_process = False

    def trigger(self, reason: str = "") -> None:
        """Fire the switch: create the flag file and set the in-process flag."""
        with self._lock:
            self._in_process = True
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.flag_path.write_text(f"{time.time():.3f} {reason}\n", encoding="utf-8")

    def clear(self) -> None:
        with self._lock:
            self._in_process = False
        with contextlib.suppress(FileNotFoundError):
            self.flag_path.unlink()

    def is_killed(self) -> bool:
        """Checked before every tool call and LLM call."""
        if self.flag_path.exists():
            return True
        with self._lock:
            return self._in_process

    def wait_until_clear(self, timeout_s: float = 30.0) -> bool:
        """Block until the flag is gone; returns False on timeout."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if not self.is_killed():
                return True
            time.sleep(0.05)
        return False


def install_signal_handlers(kill_switch: KillSwitch) -> None:
    """Wire SIGINT/SIGTERM to the kill switch for the whole process."""

    def handler(signum, _frame):  # noqa: ANN001 - stdlib signature
        kill_switch.trigger(reason=f"signal {signum}")

    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGTERM, handler)


def flag_file_exists(state_dir: Path, name: str = "agent") -> bool:
    """Small helper for the CLI and the dashboard (does not touch the flag)."""
    return (Path(state_dir) / f".{name}.KILL").exists()


def os_signal_name(signum: int) -> str:
    try:
        return signal.Signals(signum).name
    except ValueError:
        return str(signum)
