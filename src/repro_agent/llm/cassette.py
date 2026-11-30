"""LLM cassette store (B4).

Cassettes record REAL model responses keyed by a hash of (role, prompt
version, structured inputs). Replay mode reads them; record mode writes
them. Only real recorded responses may ever live in llm_cassettes/ — the
`make record-cassettes` target is the only writer, and it requires a live
API key.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..models import sha256_text


class CassetteStore:
    """JSON-file cassette store keyed by a deterministic hash."""

    def __init__(self, directory: Path) -> None:
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def key(role: str, prompt_version: str, inputs: dict[str, Any]) -> str:
        canonical = json.dumps({"role": role, "prompt_version": prompt_version,
                                "inputs": inputs}, sort_keys=True)
        return sha256_text(canonical)

    def _path(self, key: str) -> Path:
        return self.dir / f"{key}.json"

    def save(self, key: str, role: str, prompt_version: str,
             inputs: dict[str, Any], response: dict[str, Any]) -> Path:
        path = self._path(key)
        payload = {
            "role": role,
            "prompt_version": prompt_version,
            "inputs": inputs,
            "response": response,
        }
        path.write_text(json.dumps(payload, indent=2, sort_keys=True),
                        encoding="utf-8")
        return path

    def load(self, key: str) -> dict[str, Any] | None:
        path = self._path(key)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None

    def has(self, key: str) -> bool:
        return self._path(key).exists()
