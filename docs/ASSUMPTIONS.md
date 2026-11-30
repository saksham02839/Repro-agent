# ASSUMPTIONS

Reasonable assumptions made while building, per the operating rules. Each is
recorded here so reviewers can overrule it.

1. **Demo target build system is GNU Make.** The build machine has no cmake and apt
   has no network. `demo-target/` uses a Makefile; the sandbox image still installs
   cmake so CMake-based targets would work too.
2. **The local sandbox backend is used for all local verification.** Docker is not
   available on the build machine. The Docker backend is fully implemented, its
   hardening flags are unit-tested against a mocked docker CLI, and
   `make verify-docker` runs it for real on a machine with Docker. The local backend
   is documented as a development aid, not a security boundary.
3. **LLM provider default is Anthropic**, with an OpenAI-compatible provider also
   implemented. Model names come from `LLM_MODEL_FAST` / `LLM_MODEL_STRONG`
   environment variables. No secrets are hard-coded.
4. **Keyless verification uses two clearly labelled modes**: `LLM_MODE=replay`
   (cassettes of real recorded responses, recorded by the human with
   `make record-cassettes`) and `LLM_MODE=off` (a deterministic rules-based
   fallback that is labelled as such in the trace and the report). Neither is ever
   presented as live model output.
5. **LocalForge is the default forge for the demo.** It is a local bare git repo plus
   a CI runner script, so judges can run the whole pipeline offline without a GitHub
   token. GitHubForge is implemented against the GitHub REST API for real use.
6. **Comment posting in the demo is dry-run by default** (`DRY_RUN=true`): comments
   are written to the LocalForge comment files, not pushed anywhere. The idempotency
   key still guarantees no duplicate posting.
7. **ASan is enabled via gcc on the local backend** (`-fsanitize=address,undefined`),
   matching what the Docker image provides with clang. `ASAN_OPTIONS=detect_leaks=0`
   in both.
8. **Time budgets:** the demo is designed to finish in well under 2.5 minutes on the
   local backend with small inputs; the fuzz and N-run repetition budgets are small
   by default and configurable.
9. **The C demo target bug is a heap-buffer-overflow** in a parser
   (`demo-target/src/parser.c`), introduced by one commit whose message is benign —
   this matches the flagship scenario and the sample report in the spec.
