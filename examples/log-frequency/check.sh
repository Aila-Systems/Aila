#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
require_example_commands log-frequency python3
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
printf '%s\n' ёж кот кит кот кит > "$work/log input"
printf '%s\n' '[["кот",2],["кит",2],["ёж",1]]' > "$work/expected"
printf '%s\n' '[]' > "$work/empty"
cp "$work/log input" "$work/invalid"
printf '\377' >> "$work/invalid"

for profile in debug release; do
    record_example_profile "$profile" START
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path examples/log-frequency/ailang.toml --target-dir "$work/build"
    program=$work/build/$profile/log-frequency
    "$program" "$work/log input" > "$work/actual"
    cmp "$work/expected" "$work/actual"
    python3 - "$work/log input" <<'PY' | "$program" - > "$work/actual"
import os
from pathlib import Path
import sys

for byte in Path(sys.argv[1]).read_bytes():
    os.write(1, bytes([byte]))
PY
    cmp "$work/expected" "$work/actual"
    "$program" < /dev/null > "$work/actual"
    cmp "$work/empty" "$work/actual"
    status=0
    "$program" "$work/invalid" > "$work/actual" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/actual" ]
    grep -Fxq 'invalid UTF-8 at byte 33' "$work/error"
    record_example_profile "$profile" PASS
done
printf '%s\n' 'PASS log-frequency: file, one-byte stdin writes, empty input and invalid UTF-8'
