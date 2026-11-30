#!/bin/sh
# Unit test runner: run the parser on every input and diff against expected
# outputs. Exit 0 when all inputs parse and match.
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
