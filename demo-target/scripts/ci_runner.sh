#!/bin/bash
# ci_runner.sh — the local CI runner used by LocalForge.
#
# Builds and tests one pushed commit of the demo repository and records a
# pass/fail/unbuildable run with logs and artifacts, mirroring what a real
# CI system stores for the agent to consume.
#
# Environment contract (provided by LocalForge):
#   COMMIT_SHA      sha to check out and build
#   REPO_GIT        path to the bare repository
#   WORK_ROOT       directory for throwaway workspaces
#   RUNS_DIR        directory for run JSON files + index.jsonl
#   LOGS_DIR        directory for job logs
#   ARTIFACTS_DIR   directory for job artifacts (e.g. crash files)
#   CI_JOBS         space-separated job list (default: test fuzz-smoke)
#   CI_SIMULATE     none | infra | flaky (demo instrumentation for scenario C)
set -u

: "${COMMIT_SHA:?COMMIT_SHA is required}"
: "${REPO_GIT:?REPO_GIT is required}"
: "${WORK_ROOT:?WORK_ROOT is required}"
: "${RUNS_DIR:?RUNS_DIR is required}"
: "${LOGS_DIR:?LOGS_DIR is required}"
: "${ARTIFACTS_DIR:?ARTIFACTS_DIR is required}"
JOBS="${CI_JOBS:-test fuzz-smoke}"
SIMULATE="${CI_SIMULATE:-none}"
JOB_STATUS=""
JOB_LOGS=""

mkdir -p "$RUNS_DIR" "$LOGS_DIR" "$ARTIFACTS_DIR" "$WORK_ROOT"

WORKSPACE="$WORK_ROOT/$COMMIT_SHA"
rm -rf "$WORKSPACE"
git clone -q "$REPO_GIT" "$WORKSPACE" 2>/dev/null
git -C "$WORKSPACE" checkout -q "$COMMIT_SHA" 2>/dev/null || {
    echo "runner: cannot check out $COMMIT_SHA" >&2
    exit 2
}

RUN_ID="ci-$COMMIT_SHA"
SAN_FLAGS="-fsanitize=address,undefined -fno-omit-frame-pointer -g -O0"
JOB_STATUS=""

run_job() {
    # run_job <name> <command...>
    local name="$1"; shift
    local log="$LOGS_DIR/$RUN_ID.$name.log"
    local art="$ARTIFACTS_DIR/$RUN_ID"
    mkdir -p "$art"
    if [ "$name" = "fuzz-smoke" ]; then
        (cd "$WORKSPACE" && ARTIFACT_DIR="$art" make fuzz-smoke CFLAGS="$SAN_FLAGS") \
            > "$log" 2>&1
    else
        (cd "$WORKSPACE" && make "$name" CFLAGS="$SAN_FLAGS") > "$log" 2>&1
    fi
    local code=$?
    echo "$code"
}

is_unbuildable() {
    # A build failure, not a test failure: compiler/linker errors in the log.
    # (make exits 2 for any recipe failure, so the exit code alone cannot
    # distinguish "does not compile" from "tests failed". The ": error:"
    # shape is the compiler signature; sanitizer "runtime error:" lines do
    # not match it.)
    local log="$1"
    grep -Eq ": error:|undefined reference|cannot find -l" "$log"
}

record_job() {
    # record_job <name> <status> <logfile>
    JOB_STATUS="$JOB_STATUS\"$1\":\"$2\","
    JOB_LOGS="$JOB_LOGS\"$1\":\"$3\","
}

if [ "$SIMULATE" = "infra" ]; then
    # Scenario C (infra): record an infrastructure failure, no code blame.
    printf 'runner: ERROR: job runner OOM-killed (simulated infra failure)\n' \
        > "$LOGS_DIR/$RUN_ID.infra.log"
    cat > "$RUNS_DIR/$RUN_ID.json" <<EOF
{
  "run_id": "$RUN_ID",
  "sha": "$COMMIT_SHA",
  "status": "infra_failed",
  "jobs": {"build": "skipped", "simulated": "infra"},
  "job_logs": {"infra": "$LOGS_DIR/$RUN_ID.infra.log"},
  "artifacts_dir": "$ARTIFACTS_DIR/$RUN_ID",
  "logs_dir": "$LOGS_DIR"
}
EOF
    echo "$RUN_ID $COMMIT_SHA infra_failed" >> "$RUNS_DIR/index.jsonl"
    echo "ci_runner: $RUN_ID -> infra_failed (simulated)"
    exit 0
fi

STATUS="pass"
for job in $JOBS; do
    if [ "$SIMULATE" = "flaky" ] && [ "$job" = "test" ]; then
        # Scenario C (flaky): a deterministic mixed result — run the suite
        # twice and inject a failure before the second run.
        (cd "$WORKSPACE" && make test CFLAGS="$SAN_FLAGS") > "$LOGS_DIR/$RUN_ID.test.log" 2>&1
        c1=$?
        printf 'a line with no equals sign at all\n' >> "$WORKSPACE/tests/inputs/basic.ini"
        (cd "$WORKSPACE" && make test CFLAGS="$SAN_FLAGS") >> "$LOGS_DIR/$RUN_ID.test.log" 2>&1
        c2=$?
        if [ "$c1" -eq 0 ] && [ "$c2" -ne 0 ]; then
            record_job "$job" "flaky" "$LOGS_DIR/$RUN_ID.test.log"
            STATUS="flaky_failed"
        else
            record_job "$job" "pass" "$LOGS_DIR/$RUN_ID.test.log"
        fi
        continue
    fi
    code=$(run_job "$job")
    LOG="$LOGS_DIR/$RUN_ID.$job.log"
    if [ "$code" -eq 0 ]; then
        record_job "$job" "pass" "$LOG"
    elif [ "$code" -eq 127 ] || is_unbuildable "$LOG"; then
        # Command not found, or a compile/link error -> unbuildable.
        record_job "$job" "unbuildable" "$LOG"
        STATUS="unbuildable"
    else
        record_job "$job" "fail" "$LOGS_DIR/$RUN_ID.$job.log"
        if [ "$job" = "build" ] || [ "$STATUS" = "pass" ]; then
            STATUS="fail"
        fi
    fi
done

# unbuildable takes precedence only if every job failed to build.
if [ "$STATUS" = "unbuildable" ]; then
    FINAL="unbuildable"
elif [ "$STATUS" = "flaky_failed" ]; then
    FINAL="flaky_failed"
elif [ "$STATUS" = "fail" ]; then
    FINAL="fail"
else
    FINAL="pass"
fi

JOB_STATUS="${JOB_STATUS%,}"
JOB_LOGS="${JOB_LOGS%,}"
cat > "$RUNS_DIR/$RUN_ID.json" <<EOF
{
  "run_id": "$RUN_ID",
  "sha": "$COMMIT_SHA",
  "status": "$FINAL",
  "jobs": {$JOB_STATUS},
  "job_logs": {$JOB_LOGS},
  "artifacts_dir": "$ARTIFACTS_DIR/$RUN_ID",
  "logs_dir": "$LOGS_DIR"
}
EOF
echo "$RUN_ID $COMMIT_SHA $FINAL" >> "$RUNS_DIR/index.jsonl"
echo "ci_runner: $RUN_ID -> $FINAL"
exit 0
