#!/bin/sh
# Fuzz-smoke job: run the parser over a deterministic corpus of generated
# configs. On a crash, save the crashing input as a CI artifact and fail.
#
# The corpus is fully deterministic (no RNG), so a crash is reproducible.
set -u

BIN=./miniparse
ARTIFACT_DIR=${ARTIFACT_DIR:-artifacts}
mkdir -p "$ARTIFACT_DIR" /tmp/fuzz_smoke

i=0
while [ "$i" -lt 300 ]; do
    # Value length varies deterministically in [1, 200]; lengths > VALUE_MAX
    # (64) trip the heap-buffer-overflow on the buggy commit.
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
