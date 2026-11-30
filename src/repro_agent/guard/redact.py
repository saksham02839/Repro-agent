"""Secret redaction.

A scrubber applied to prompts, logs and outgoing comments so nothing that
looks like a credential ever leaves the machine through an LLM prompt or a
posted comment. It is deliberately conservative: a hit means the token is
removed, not that the run fails.
"""

from __future__ import annotations

import re

# Patterns for common credential shapes. Matched case-insensitively.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "anthropic_key",
        re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}"),
    ),
    (
        "openai_key",
        re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    ),
    (
        "github_token",
        re.compile(r"(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})"),
    ),
    (
        "bearer",
        re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{16,}"),
    ),
    (
        "aws_key",
        re.compile(r"AKIA[0-9A-Z]{16}"),
    ),
    (
        "private_key",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
                   re.DOTALL),
    ),
]

_REDACTED = "[REDACTED]"


def redact(text: str) -> str:
    """Remove anything that looks like a secret from free text."""
    out = text
    for _name, pattern in _PATTERNS:
        out = pattern.sub(_REDACTED, out)
    return out


def find_secrets(text: str) -> list[str]:
    """Return the names of patterns that would be redacted (for audits)."""
    return [name for name, pattern in _PATTERNS if pattern.search(text)]


def scrub_env(env: dict[str, str]) -> dict[str, str]:
    """Drop credential-looking values from a sandbox environment dict."""
    scrubbed: dict[str, str] = {}
    for key, value in env.items():
        upper = key.upper()
        if any(token in upper for token in ("KEY", "TOKEN", "SECRET", "PASSWORD")):
            continue
        scrubbed[key] = value
    return scrubbed
