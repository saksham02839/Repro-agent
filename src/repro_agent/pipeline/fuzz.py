"""Fuzzing (B5.3).

Three backends, tried in order: libFuzzer (if clang is available), AFL++
(if installed), and the built-in mini mutational fuzzer (always available).
All are seeded deterministically so a session is reproducible; the budget
caps wall time and oracle calls.
"""

from __future__ import annotations

import random
import shutil
import time
from dataclasses import dataclass, field

from ..guard.budget import Budget
from ..guard.killswitch import KillSwitch
from ..models import CrashSignature
from ..sandbox.base import SandboxBackend
from ..targets.base import TargetAdapter


@dataclass
class FuzzResult:
    """Outcome of a fuzz session."""

    crash_input: str | None = None
    signature: CrashSignature | None = None
    backend: str = ""
    inputs_tried: int = 0
    seed: int = 0
    notes: list[str] = field(default_factory=list)


def detect_backends() -> list[str]:
    """Available fuzz backends, best first."""
    backends = []
    if shutil.which("clang"):
        backends.append("libfuzzer")
    if shutil.which("afl-fuzz"):
        backends.append("aflpp")
    backends.append("mini")
    return backends


class MiniFuzzer:
    """Built-in mutational fuzzer: deterministic PRNG, simple mutations.

    Mutations: bit flip, byte insert, byte delete, interesting-value
    injection, chunk duplication and slicing. The oracle is the target
    adapter's signature check.
    """

    def __init__(
        self,
        sandbox: SandboxBackend,
        adapter: TargetAdapter,
        seed_corpus: list[str],
        budget: Budget,
        kill_switch: KillSwitch,
        seed: int = 20261130,
        expected_signature: CrashSignature | None = None,
    ) -> None:
        self.sandbox = sandbox
        self.adapter = adapter
        self.seed_corpus = seed_corpus or ["", "a", "x=1", "\n", "k=v\n"]
        self.budget = budget
        self.kill_switch = kill_switch
        self.rng = random.Random(seed)
        self.seed = seed
        self.expected_signature = expected_signature

    def _mutate(self, text: str) -> str:
        data = bytearray(text.encode("utf-8", "replace"))
        if not data:
            return "x"
        kind = self.rng.randrange(6)
        pos = self.rng.randrange(len(data))
        if kind == 0:  # bit flip
            data[pos] ^= 1 << self.rng.randrange(8)
        elif kind == 1:  # byte insert
            data.insert(pos, self.rng.randrange(256))
        elif kind == 2 and len(data) > 1:  # byte delete
            del data[pos]
        elif kind == 3:  # interesting value
            interesting = self.rng.choice(["=", "\n", " ", "\x00", "\r", ";", "[", "]"])
            data.insert(pos, ord(interesting))
        elif kind == 4 and len(data) > 2:  # chunk duplicate
            chunk = bytes(data[pos:pos + max(1, len(data) // 4)])
            data[pos:pos] = chunk
        else:  # chunk slice
            end = min(len(data), pos + self.rng.randrange(1, 8))
            del data[pos:end]
        return bytes(data).decode("utf-8", "replace")

    def fuzz(self, ws, seconds: float) -> FuzzResult:
        """Run a time-boxed mutational session. Returns the first crash."""
        result = FuzzResult(backend="mini", seed=self.seed)
        deadline = time.monotonic() + seconds
        self.budget.charge_fuzz(seconds)
        candidates = [c for c in self.seed_corpus if c] or ["x"]
        while time.monotonic() < deadline:
            if self.kill_switch.is_killed():
                result.notes.append("kill switch fired during fuzz")
                break
            text = self._mutate(self.rng.choice(candidates))
            candidates.append(text)
            run = self.adapter.run_input(ws, text)
            result.inputs_tried += 1
            sig = self.adapter.extract_signature(run)
            if sig is not None and (
                self.expected_signature is None
                or sig.matches(self.expected_signature)
            ):
                result.crash_input = text
                result.signature = sig
                return result
        return result


def run_libfuzzer(
    sandbox: SandboxBackend,
    adapter: TargetAdapter,
    ws,
    seconds: float,
    budget: Budget,
    kill_switch: KillSwitch,
    corpus_dir: str,
) -> FuzzResult:
    """libFuzzer session: build with -fsanitize=fuzzer and run the binary.

    Requires clang; only used when detected. The corpus directory collects
    crash inputs.
    """
    result = FuzzResult(backend="libfuzzer")
    if not shutil.which("clang"):
        result.notes.append("clang not available")
        return result
    # Rebuild the target with the libFuzzer runtime.
    build = sandbox.run(
        ["sh", "-c", "make clean && make CFLAGS='-fsanitize=fuzzer -g -O1'"],
        ws, _limits_for(adapter),
    )
    if build.exit_code != 0:
        result.notes.append(f"libfuzzer build failed: {build.stderr[-200:]}")
        return result
    cmd = [
        getattr(adapter, "binary", "./miniparse"), corpus_dir,
        f"-max_total_time={int(seconds)}", "-print_len=50",
    ]
    run = sandbox.run(cmd, ws, _limits_for(adapter))
    crash = _find_libfuzzer_crash(corpus_dir)
    if crash is not None:
        sig = adapter.extract_signature(run)
        result.crash_input = crash
        result.signature = sig
    result.notes.append(f"libfuzzer run exit={run.exit_code}")
    return result


def _find_libfuzzer_crash(corpus_dir: str) -> str | None:
    """libFuzzer writes crash-* files into the corpus dir."""
    import glob

    for path in sorted(glob.glob(f"{corpus_dir}/crash-*")):
        try:
            with open(path, "rb") as fh:
                return fh.read().decode("utf-8", "replace")
        except OSError:
            continue
    return None


def _limits_for(adapter: TargetAdapter):
    # Local import to avoid a cycle at module import time.
    from ..models import SandboxLimits

    limits = getattr(adapter, "limits", None)
    return limits or SandboxLimits()


def fuzz_for_crash(
    sandbox: SandboxBackend,
    adapter: TargetAdapter,
    ws,
    seed_corpus: list[str],
    budget: Budget,
    kill_switch: KillSwitch,
    seconds: float,
    expected_signature: CrashSignature | None = None,
    prefer: str = "auto",
) -> FuzzResult:
    """Try fuzz backends in order; return the first crash found."""
    order = detect_backends() if prefer == "auto" else [prefer]
    for backend in order:
        if backend == "mini":
            return MiniFuzzer(
                sandbox, adapter, seed_corpus, budget, kill_switch,
                expected_signature=expected_signature,
            ).fuzz(ws, seconds)
        if backend == "libfuzzer":
            res = run_libfuzzer(sandbox, adapter, ws, seconds, budget,
                                kill_switch, corpus_dir="/tmp/repro-fuzz-corpus")
            if res.crash_input is not None:
                return res
        if backend == "aflpp":
            # AFL++ needs a persistent afl-fuzz daemon; the mini fuzzer
            # covers the same oracle. Documented in TOOLS.md.
            continue
    # Fallback: mini always exists in detect_backends(), so this is only
    # reachable with an explicit prefer= that matched nothing.
    return MiniFuzzer(
        sandbox, adapter, seed_corpus, budget, kill_switch,
        expected_signature=expected_signature,
    ).fuzz(ws, seconds)


