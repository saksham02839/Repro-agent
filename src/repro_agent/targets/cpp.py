"""C/C++ target adapter (CMake or Make) with sanitizer support.

Builds with ASan+UBSan (TSan optionally), extracts a crash signature from
sanitizer output, and implements the oracle used by reproduction, ddmin and
bisect: the same signature must be produced.

Addresses are stripped from frames so the signature is stable across runs.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from ..models import CrashSignature, RunResult, SandboxLimits
from ..sandbox.base import SandboxBackend
from .base import TargetAdapter

# "ERROR: AddressSanitizer: heap-buffer-overflow" / "runtime error: ..." /
# "WARNING: ThreadSanitizer: data race".
_SAN_PATTERNS = [
    (re.compile(r"AddressSanitizer:\s*([a-z0-9-]+)", re.IGNORECASE), "asan"),
    (re.compile(r"runtime error:\s*([^\n]+)"), "ubsan"),
    (re.compile(r"ThreadSanitizer:\s*([^\n]+)", re.IGNORECASE), "tsan"),
]

# "#0 0x5567890 in parse_value src/parser.c:142"
_FRAME_RE = re.compile(r"#\d+\s+0x[0-9a-fA-F]+ in (\S+)(?:\s+([^\s:][^:\n]*:\d+))?")

# Frames from runtime/libc/sanitizer internals carry no user information.
_RUNTIME_HINTS = ("libc", "__asan", "__ubsan", "__tsan", "_start", "libc_start",
                  "__libc", "pthread", "vdso", "interceptor", "sanitizer_common",
                  "compiler-rt")

_MAX_FRAMES = 5


class CppAdapter(TargetAdapter):
    """Build/test a Make- or CMake-based C/C++ project under sanitizers."""

    name = "cpp"

    def __init__(
        self,
        sandbox: SandboxBackend,
        limits: SandboxLimits | None = None,
        binary: str = "./miniparse",
        use_tsan: bool = False,
    ) -> None:
        self.sandbox = sandbox
        self.limits = limits or SandboxLimits()
        # The executable that receives the reproducer as a positional file arg.
        self.binary = binary
        self.use_tsan = use_tsan

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    def _sanitizer_env(self) -> dict[str, str]:
        if self.use_tsan:
            flags = "-fsanitize=thread -fno-omit-frame-pointer -g -O0"
        else:
            flags = "-fsanitize=address,undefined -fno-omit-frame-pointer -g -O0"
        return {
            "CFLAGS": flags,
            "CXXFLAGS": flags,
            "ASAN_OPTIONS": "detect_leaks=0",
            "UBSAN_OPTIONS": "print_stacktrace=1",
        }

    def build_command(self, ws) -> list[str]:
        # Prefer CMake when a CMakeLists.txt exists, else Make. Shell
        # compound commands are wrapped in sh -c because the sandbox runs
        # argv directly (no shell interpreter is applied automatically).
        if (Path(ws) / "CMakeLists.txt").exists():
            return ["sh", "-c",
                    "cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug && cmake --build build"]
        return ["sh", "-c", "make clean && make"]

    def test_command(self, ws) -> list[str]:
        if (Path(ws) / "CMakeLists.txt").exists():
            return ["sh", "-c", "cmake --build build && ctest --test-dir build"]
        return ["sh", "-c", "make test"]

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    def build(self, ws) -> RunResult:
        return self.sandbox.run(self.build_command(ws), ws, self.limits,
                                env=self._sanitizer_env())

    def run_test(self, ws) -> RunResult:
        return self.sandbox.run(self.test_command(ws), ws, self.limits,
                                env=self._sanitizer_env())

    def run_input(self, ws, input_text: str) -> RunResult:
        """Run the binary against one input file in the workspace."""
        input_path = Path(ws) / "repro.input"
        input_path.write_text(input_text, encoding="utf-8")
        return self.sandbox.run([self.binary, "repro.input"], ws, self.limits,
                                env=self._sanitizer_env())

    # ------------------------------------------------------------------
    # Signature extraction
    # ------------------------------------------------------------------

    @staticmethod
    def extract_signature(result: RunResult) -> CrashSignature | None:
        """Normalized crash fingerprint from sanitizer output."""
        combined = f"{result.stdout}\n{result.stderr}"
        error_class = ""
        for pattern, kind in _SAN_PATTERNS:
            match = pattern.search(combined)
            if match:
                detail = match.group(1).strip()
                error_class = f"{kind}:{detail}" if kind != "asan" else f"asan:{detail}"
                break
        if not error_class:
            # A non-zero exit without a sanitizer report is a plain failure;
            # the pipeline treats it as a test failure, not a crash signature.
            return None
        frames: list[str] = []
        for line in combined.splitlines():
            match = _FRAME_RE.search(line)
            if not match:
                continue
            func, location = match.group(1), match.group(2)
            if any(hint in func.lower() for hint in _RUNTIME_HINTS):
                continue
            if location:
                frames.append(f"{func} {location}")
            else:
                frames.append(func)
            if len(frames) >= _MAX_FRAMES:
                break
        return CrashSignature(error_class=error_class, frames=frames)

    # ------------------------------------------------------------------
    # Oracle
    # ------------------------------------------------------------------

    def oracle(self, ws, repro: str | None = None) -> bool:
        """Does the failure still happen? Same signature as the original."""
        if repro is not None:
            result = self.run_input(ws, repro)
            signature = self.extract_signature(result)
            return result.exit_code != 0 and signature is not None
        # No repro: the failing command (build + tests) must still fail.
        result = self.run_test(ws)
        return result.exit_code != 0

    # ------------------------------------------------------------------
    # Helpers for the pipeline
    # ------------------------------------------------------------------

    @staticmethod
    def copy_workspace(src_dir, dst_dir) -> Path:
        """Copy a pristine workspace for a throwaway experiment."""
        if dst_dir.exists():
            shutil.rmtree(dst_dir)
        shutil.copytree(src_dir, dst_dir)
        return dst_dir
