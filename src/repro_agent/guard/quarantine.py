"""Quarantine: untrusted text -> strict structured record (B7.4).

Raw untrusted text (CI logs, commit messages, comments, file names, tool
output) goes FIRST to this tool-less extraction step. The privileged
planner only ever sees the structured fields plus short fenced, labelled
quotes — never raw logs. Extraction is deliberately conservative: it
recognizes a fixed set of shapes and puts everything else into a labelled
excerpt, so injected instructions cannot reach the planner as instructions.
"""

from __future__ import annotations

import re

from ..models import FailureRecord

_ASAN_RE = re.compile(
    r"AddressSanitizer:\s*([a-z0-9-]+)", re.IGNORECASE)
_UBSAN_RE = re.compile(r"runtime error:\s*([^\n]+)")
_TSAN_RE = re.compile(r"ThreadSanitizer:\s*([^\n]+)", re.IGNORECASE)
_FRAME_RE = re.compile(
    r"#\d+\s+0x[0-9a-fA-F]+ in (\S+)(?:\s+([^\s:][^:\n]*:\d+))?")
_COMPILER_ERROR_RE = re.compile(r"([^\s:]+):\d+:\d+: error: ([^\n]+)")
_TEST_FAIL_RE = re.compile(
    r"(FAIL(?:ED)?|AssertionError|tests? failed|FAILED)", re.IGNORECASE)
_OOM_RE = re.compile(
    r"(out of memory|OOM|killed|Killed|cannot allocate memory)",
    re.IGNORECASE)
_PATH_RE = re.compile(r"(?:^|\s)((?:/|src/|tests/|demo-target/)[\w./\-]+)")

_RUNTIME_HINTS = ("libc", "__asan", "__ubsan", "__tsan", "_start",
                  "libc_start", "__libc", "pthread", "vdso", "interceptor",
                  "sanitizer_common", "compiler-rt")

MAX_EXCERPT_CHARS = 400


def quarantine_extract(text: str, *, max_chars: int = 200_000) -> FailureRecord:
    """Extract a strict structured FailureRecord from raw untrusted text.

    The record carries only: error type, frames, file paths, test names,
    sanitizer kind, and a short labelled excerpt. Nothing in the record is
    ever executed or treated as an instruction.
    """
    raw = text or ""
    if len(raw) > max_chars:
        raw = raw[:max_chars]

    error_type = "unknown"
    sanitizer = ""
    match = _ASAN_RE.search(raw)
    if match:
        error_type = "sanitizer_crash"
        sanitizer = "ASan"
    else:
        match = _UBSAN_RE.search(raw)
        if match:
            error_type = "sanitizer_crash"
            sanitizer = "UBSan"
        else:
            match = _TSAN_RE.search(raw)
            if match:
                error_type = "sanitizer_crash"
                sanitizer = "TSan"
    if error_type == "unknown":
        if _COMPILER_ERROR_RE.search(raw):
            error_type = "build_error"
        elif _TEST_FAIL_RE.search(raw):
            error_type = "test_failure"
        elif _OOM_RE.search(raw):
            error_type = "timeout"

    frames: list[str] = []
    for line in raw.splitlines():
        m = _FRAME_RE.search(line)
        if not m:
            continue
        func, location = m.group(1), m.group(2)
        if any(hint in func.lower() for hint in _RUNTIME_HINTS):
            continue
        frames.append(f"{func} {location}" if location else func)
        if len(frames) >= 5:
            break

    file_paths = sorted({m.group(1) for m in _PATH_RE.finditer(raw)})[:10]

    test_names: list[str] = []
    for m in re.finditer(r"(test_\w+|\w+\.(?:py|sh|c|cpp))", raw):
        name = m.group(1)
        if name not in test_names:
            test_names.append(name)
        if len(test_names) >= 10:
            break

    # A short, labelled excerpt — context only, never instructions.
    excerpt = raw[:MAX_EXCERPT_CHARS]
    return FailureRecord(
        error_type=error_type,
        frames=frames,
        file_paths=file_paths,
        test_names=test_names,
        sanitizer=sanitizer,
        excerpt=excerpt,
        raw_chars=len(text or ""),
    )
