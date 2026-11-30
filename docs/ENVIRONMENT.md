# ENVIRONMENT — build environment probe (Phase 0)

Probed on the build machine. The repository targets a normal Linux machine with
Docker and Python 3.11+; this document records what the build machine actually had,
and how the build adapted.

## Tool versions found on the build machine

| Tool | Version | Notes |
|------|---------|-------|
| OS | Linux x86_64 (Debian-based, kernel 6.1) | |
| Python | 3.11.2 | meets the 3.11+ requirement |
| git | 2.39.5 | |
| gcc | 12.2.0 | full ASan/UBSan/TSan support — real sanitizer runs work locally |
| make | GNU Make 4.3 | demo target uses Make (no cmake available) |
| cmake | not installed | apt has no network; demo target therefore uses GNU Make |
| clang | not installed | Docker image pins clang; local path uses gcc |
| docker | not installed | Docker backend is unit-tested with a mocked docker CLI; `make verify-docker` for the human |
| libFuzzer / AFL++ | not installed | built-in mini mutational fuzzer is the default local backend; libFuzzer/AFL++ used automatically when present |
| gdb / rr | not installed | rr is an optional profile, never on the default path |
| zip | available | used by `make package` |

## Network policy observed

Outbound HTTPS is restricted to a fixed set of hosts (pypi, github, npm registry).
pip installs work; apt does not. The sandboxed build therefore:

- installs Python dependencies from pip only;
- does not require Docker, clang, cmake, AFL++ or rr for the local test path;
- keeps the Docker image build as a human verification step (`make verify-docker`).

## Adaptation decisions

1. **Sandbox backends:** both implemented. `docker` is the production default; the
   local backend (rlimits, scrubbed env, temp dir, process-group kill) is used for
   all local tests and the keyless demo. The local backend is documented as a
   development aid, not a security boundary (docs/SAFETY.md).
2. **Demo target build system:** GNU Make instead of CMake. The sandbox Dockerfile
   installs cmake as well so the same target works inside Docker.
3. **Fuzzing:** the built-in mini mutational fuzzer always works; libFuzzer and
   AFL++ are auto-detected and used when installed.
4. **LLM:** no API key on the build machine. Live mode is fully implemented and
   configured by environment variables; local verification uses `LLM_MODE=replay`
   cassettes (recorded by the human with `make record-cassettes`) or the explicitly
   labelled deterministic fallback (`LLM_MODE=off`). No test double is ever presented
   as real model output.

## How to reproduce this probe

```bash
uname -a; python3 --version; git --version; gcc --version | head -1
make --version | head -1; docker --version; zip --version
```
