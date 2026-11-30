#!/bin/bash
# make_history.sh — deterministically generate ~30 commits for the miniparse
# demo repository.
#
# Layout of the generated history (scenario selection by branch/tag):
#   main           ~30 commits: benign work, two unbuildable pairs (bisect
#                  skipping), one culprit commit "Speed up key parsing" that
#                  introduces the heap-buffer-overflow (scenario A / A2).
#   tag scenario-a   main HEAD.
#   tag scenario-c   main HEAD (the demo runs the CI runner with an infra
#                  simulation on this ref).
#   branch scenario-d  branched from the culprit's parent: a different bug
#                  ("Normalize values to uppercase") that fails the unit tests
#                  without crashing — scenario D.
#   tag scenario-b   the culprit's parent: contains the racy --threads mode
#                  (TSan data race) — scenario B, best effort.
#
# Deterministic: fixed author, fixed timestamps, no randomness. Re-running
# into a non-empty directory fails loudly.
#
# Usage: make_history.sh [target-dir]   (default: ../demo-run/history/miniparse)
set -eu

TARGET="${1:-$(cd "$(dirname "$0")/../.." && pwd)/demo-run/history/miniparse}"

if [ -e "$TARGET" ] && [ -n "$(ls -A "$TARGET" 2>/dev/null)" ]; then
    echo "make_history.sh: target '$TARGET' already exists and is not empty" >&2
    exit 1
fi
rm -rf "$TARGET"
mkdir -p "$TARGET"
cd "$TARGET"

# Fixed identity and a fixed, incrementing clock -> byte-identical history.
export GIT_AUTHOR_NAME="Demo Dev"
export GIT_AUTHOR_EMAIL="dev@example.com"
export GIT_COMMITTER_NAME="Demo Dev"
export GIT_COMMITTER_EMAIL="dev@example.com"
BASE_TS="2026-11-01T10:00:00"
step=0

commit() {
    # commit <message>; bumps the fixed clock by one minute per commit.
    step=$((step + 1))
    epoch=$(( $(date -u -d "$BASE_TS" +%s) + (step - 1) * 60 ))
    export GIT_AUTHOR_DATE="$(date -u -d "@$epoch" +%Y-%m-%dT%H:%M:%SZ)"
    export GIT_COMMITTER_DATE="$GIT_AUTHOR_DATE"
    git add -A
    git commit -q -m "$1"
}

# ---------------------------------------------------------------------------
# Parser sources: SAFE (pre-culprit) and BUGGY (culprit "Speed up key
# parsing"). The only difference is the bounds check in parse_value().
# ---------------------------------------------------------------------------
write_parser_safe() {
cat > src/parser.c <<'EOF'
#include <stdlib.h>
#include <string.h>

#include "parser.h"

static const char *ltrim(const char *s)
{
    while (*s == ' ' || *s == '\t') {
        s++;
    }
    return s;
}

static char *rtrim(char *s)
{
    char *end = s + strlen(s);
    while (end > s && (end[-1] == ' ' || end[-1] == '\t')) {
        end--;
    }
    *end = '\0';
    return s;
}

char *parse_value(const char *line)
{
    const char *eq = strchr(line, '=');
    if (eq == NULL) {
        return NULL;
    }
    const char *start = ltrim(eq + 1);
    char *out = malloc(VALUE_MAX + 1);
    if (out == NULL) {
        return NULL;
    }
    /* Copy at most VALUE_MAX chars, then NUL-terminate: long values are
     * safely truncated. */
    size_t i = 0;
    while (i < VALUE_MAX && start[i] != '\0') {
        out[i] = start[i];
        i++;
    }
    out[i] = '\0';
    return out;
}

char *parse_key(const char *line)
{
    const char *eq = strchr(line, '=');
    size_t n = eq != NULL ? (size_t)(eq - line) : strcspn(line, "\r\n");
    char *out = malloc(n + 1);
    if (out == NULL) {
        return NULL;
    }
    memcpy(out, line, n);
    out[n] = '\0';
    return rtrim(out);
}
EOF
}

write_parser_buggy() {
cat > src/parser.c <<'EOF'
/*
 * miniparse — a tiny INI/JSON-like parser used as the Repro Agent demo
 * target.
 *
 * HEAD state: this file contains the BUG introduced by the culprit commit
 * "Speed up key parsing". parse_value() copies the value with memcpy() and
 * never checks the value length against VALUE_MAX, so a value longer than
 * VALUE_MAX bytes overruns the heap buffer (ASan: heap-buffer-overflow).
 */
#include <stdlib.h>
#include <string.h>

#include "parser.h"

static const char *ltrim(const char *s)
{
    while (*s == ' ' || *s == '\t') {
        s++;
    }
    return s;
}

static char *rtrim(char *s)
{
    char *end = s + strlen(s);
    while (end > s && (end[-1] == ' ' || end[-1] == '\t')) {
        end--;
    }
    *end = '\0';
    return s;
}

char *parse_value(const char *line)
{
    const char *eq = strchr(line, '=');
    if (eq == NULL) {
        return NULL;
    }
    const char *start = ltrim(eq + 1);
    size_t n = strcspn(start, "\r\n");
    char *out = malloc(VALUE_MAX + 1);
    if (out == NULL) {
        return NULL;
    }
    /* BUG: memcpy without checking n <= VALUE_MAX. */
    memcpy(out, start, n + 1);
    return out;
}

char *parse_key(const char *line)
{
    const char *eq = strchr(line, '=');
    size_t n = eq != NULL ? (size_t)(eq - line) : strcspn(line, "\r\n");
    char *out = malloc(n + 1);
    if (out == NULL) {
        return NULL;
    }
    memcpy(out, line, n);
    out[n] = '\0';
    return rtrim(out);
}
EOF
}

write_main() {
# $1 = "upper" for the scenario-d branch, else normal.
local mode="${1:-normal}"
cat > src/main.c <<EOF
/*
 * miniparse CLI: reads a config file and prints parsed key=value lines.
 *
 * Usage:
 *   miniparse <file.ini>           parse a config file
 *   miniparse --threads <n>        stress the racy global counter (TSan demo)
 */
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "parser.h"

/* Scenario B (best effort): a global counter incremented from many threads
 * without a lock. Under TSan this is a data race; the final check also
 * fails whenever the race loses updates. */
static int g_counter = 0;

static void *worker(void *arg)
{
    long n = (long)arg;
    for (long i = 0; i < n; i++) {
        g_counter++;
    }
    return NULL;
}

static int run_threads(int n)
{
    pthread_t *threads = calloc((size_t)n, sizeof(pthread_t));
    if (threads == NULL) {
        return 1;
    }
    for (int i = 0; i < n; i++) {
        if (pthread_create(&threads[i], NULL, worker, (void *)(long)n) != 0) {
            free(threads);
            return 1;
        }
    }
    for (int i = 0; i < n; i++) {
        pthread_join(threads[i], NULL);
    }
    free(threads);
    int expected = n * n;
    printf("counter=%d expected=%d\n", g_counter, expected);
    return g_counter == expected ? 0 : 1;
}

/* Scenario D: normalize parsed values to uppercase (breaks the unit-test
 * expectations, which use lowercase — a plain test failure, no crash). */
static void normalize_value(char *v)
{
    for (char *p = v; *p != '\\0'; p++) {
        if (*p >= 'a' && *p <= 'z') {
            *p = (char)(*p - 'a' + 'A');
        }
    }
}

static int parse_file(const char *path)
{
    FILE *fh = fopen(path, "r");
    if (fh == NULL) {
        fprintf(stderr, "cannot open %s\\n", path);
        return 1;
    }
    char line[4096];
    int failures = 0;
    while (fgets(line, sizeof(line), fh) != NULL) {
        line[strcspn(line, "\\r\\n")] = '\\0';
        if (line[0] == '\\0' || line[0] == '#' || line[0] == ';') {
            continue;
        }
        if (line[0] == '[') {
            printf("%s\\n", line);
            continue;
        }
        char *key = parse_key(line);
        char *value = parse_value(line);
        if (key == NULL || value == NULL) {
            fprintf(stderr, "skip malformed line: %s\\n", line);
            free(key);
            free(value);
            failures++;
            continue;
        }
MODE_PLACEHOLDER
        printf("%s=%s\\n", key, value);
        free(key);
        free(value);
    }
    fclose(fh);
    return failures == 0 ? 0 : 1;
}

int main(int argc, char **argv)
{
    if (argc >= 3 && strcmp(argv[1], "--threads") == 0) {
        return run_threads(atoi(argv[2]));
    }
    if (argc == 2) {
        return parse_file(argv[1]);
    }
    fprintf(stderr, "usage: %s <file.ini> | --threads <n>\\n", argv[0]);
    return 2;
}
EOF
if [ "$mode" = "upper" ]; then
    sed -i 's/^MODE_PLACEHOLDER$/        normalize_value(value);/' src/main.c
else
    sed -i '/^MODE_PLACEHOLDER$/d' src/main.c
fi
}

write_makefile() {
cat > Makefile <<'EOF'
# miniparse — demo target for Repro Agent.
CC ?= gcc
CFLAGS ?= -O0 -g
BIN := miniparse
SRCS := src/main.c src/parser.c
HDR := src/parser.h

.PHONY: all test fuzz-smoke clean

all: $(BIN)

$(BIN): $(SRCS) $(HDR)
	$(CC) $(CFLAGS) -o $@ $(SRCS) -lpthread

test: $(BIN)
	mkdir -p tests/out
	sh tests/test_parser.sh

fuzz-smoke: $(BIN)
	sh scripts/fuzz_smoke.sh

clean:
	rm -f $(BIN)
	rm -rf tests/out artifacts
EOF
}

write_support_files() {
mkdir -p src tests/inputs tests/expected scripts
cat > src/parser.h <<'EOF'
#ifndef MINIPARSE_PARSER_H
#define MINIPARSE_PARSER_H

#include <stddef.h>

#define VALUE_MAX 64

char *parse_value(const char *line);
char *parse_key(const char *line);

#endif
EOF
cat > tests/inputs/basic.ini <<'EOF'
[server]
host = localhost
port = 8080
debug = 1
EOF
cat > tests/expected/basic.out <<'EOF'
[server]
host=localhost
port=8080
debug=1
EOF
cat > tests/inputs/sections.ini <<'EOF'
[database]
host = db.internal
name = orders

[web]
host = web.internal
port = 443
EOF
cat > tests/expected/sections.out <<'EOF'
[database]
host=db.internal
name=orders
[web]
host=web.internal
port=443
EOF
cat > tests/inputs/comments.ini <<'EOF'
# top comment
[cache]

; another comment
ttl = 300
enabled = yes
EOF
cat > tests/expected/comments.out <<'EOF'
[cache]
ttl=300
enabled=yes
EOF
cat > tests/test_parser.sh <<'EOF'
#!/bin/sh
set -u
BIN=./miniparse
fail=0
for f in tests/inputs/*.ini; do
    name=$(basename "$f" .ini)
    if ! "$BIN" "$f" > "tests/out/$name.out" 2> "tests/out/$name.err"; then
        echo "FAIL (nonzero exit): $f"
        fail=1
        continue
    fi
    if ! diff -u "tests/expected/$name.out" "tests/out/$name.out" > "tests/out/$name.diff"; then
        echo "FAIL (output diff): $f"
        fail=1
    fi
done
if [ "$fail" -eq 0 ]; then
    echo "all inputs passed"
fi
exit "$fail"
EOF
cat > scripts/fuzz_smoke.sh <<'EOF'
#!/bin/sh
set -u
BIN=./miniparse
ARTIFACT_DIR=${ARTIFACT_DIR:-artifacts}
mkdir -p "$ARTIFACT_DIR" /tmp/fuzz_smoke
i=0
while [ "$i" -lt 300 ]; do
    len=$(( (i * 37) % 200 + 1 ))
    {
        printf '[section]\n'
        printf 'key%d = ' "$i"
        awk -v n="$len" 'BEGIN { while (n-- > 0) printf "x" }'
        printf '\n'
    } > "/tmp/fuzz_smoke/input_$i.ini"
    if ! "$BIN" "/tmp/fuzz_smoke/input_$i.ini" > /dev/null 2> /tmp/fuzz_smoke/err_$i.txt; then
        cp "/tmp/fuzz_smoke/input_$i.ini" "$ARTIFACT_DIR/crash.bin"
        cp /tmp/fuzz_smoke/err_$i.txt "$ARTIFACT_DIR/crash.err"
        echo "CRASH on generated input $i (value length $len)"
        echo "--- sanitizer report ---"
        cat /tmp/fuzz_smoke/err_$i.txt
        exit 1
    fi
    i=$((i + 1))
done
echo "fuzz-smoke: 300 inputs, no crash"
exit 0
EOF
chmod +x tests/test_parser.sh scripts/fuzz_smoke.sh
}

# ---------------------------------------------------------------------------
# Build the history
# ---------------------------------------------------------------------------
git init -q -b main
git config user.name "Demo Dev"
git config user.email "dev@example.com"

write_support_files
write_makefile
write_parser_safe
write_main normal
cat > README.md <<'EOF'
# miniparse

A tiny INI/JSON-like parser CLI used as the Repro Agent demo target.

## Build and test

    make
    make test
    make fuzz-smoke
EOF
commit "Initial miniparse parser with tests"

# --- Benign evolution: README tweaks, new test cases, comment changes -------
for msg in \
    "Add section headers to the parser output" \
    "Document the value length limit" \
    "Add comment handling to the parser" \
    "Tighten test expectations for whitespace" \
    "Add a second test case with multiple sections" \
    "Clarify error handling in parse_key" \
    "Add threads stress mode for sanitizer testing" \
    "Bump test corpus documentation" \
    "Refactor ltrim/rtrim helpers" \
    "Add usage message to the CLI" \
    "Document fuzz-smoke job in the README" \
    "Normalize line endings in tests" ; do
    printf '\n- %s\n' "$msg" >> README.md
    commit "$msg"
done

# --- Unbuildable pair #1 (bisect must skip) --------------------------------
printf '\n/* WIP: faster parsing experiment */\nthis is not valid C\n' >> src/parser.c
commit "Add experimental faster parser (WIP)"
git checkout -q HEAD~1 -- src/parser.c
commit "Revert experimental parser, was not ready"

# More benign commits, including another unbuildable pair --------------------
for msg in \
    "Improve parser error messages" \
    "Add trailing-newline handling" \
    "Extend README with build options" \
    "Tweak Makefile targets" \
    "Add cache section to test corpus" ; do
    printf '\n- %s\n' "$msg" >> README.md
    commit "$msg"
done

printf '\tbad recipe line without tab semantics\n' >> Makefile
commit "Experiment with parallel build flags (WIP)"
git checkout -q HEAD~1 -- Makefile
commit "Drop experimental build flags"

# --- Benign commits leading up to the culprit ------------------------------
for msg in \
    "Review parser API for the config loader" \
    "Add value length documentation" \
    "Polish README quick-start" \
    "Add empty-value handling notes" ; do
    printf '\n- %s\n' "$msg" >> README.md
    commit "$msg"
done

CULPRIT_PARENT=$(git rev-parse HEAD)

# --- Culprit commit: the bug (scenario A) ----------------------------------
write_parser_buggy
commit "Speed up key parsing"
CULPRIT=$(git rev-parse HEAD)

# --- Post-culprit benign commits (the bug is NOT fixed) --------------------
for msg in \
    "Update README after parsing changes" \
    "Add more test documentation" \
    "Tweak fuzz-smoke corpus description" \
    "Review parser header comments" \
    "Final docs pass for the parser" ; do
    printf '\n- %s\n' "$msg" >> README.md
    commit "$msg"
done

# --- Scenario refs ---------------------------------------------------------
git tag scenario-a
git tag scenario-c
git tag scenario-b "$CULPRIT_PARENT"

git checkout -q -b scenario-d "$CULPRIT_PARENT"
write_main upper
commit "Normalize values to uppercase"
git tag scenario-d

git checkout -q main

echo "history ready: $TARGET"
echo "commits: $(git rev-list --count main)"
echo "culprit: $CULPRIT (Speed up key parsing)"
echo "culprit parent: $CULPRIT_PARENT"
