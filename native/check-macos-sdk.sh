#!/bin/sh
set -eu
if [ "$#" -ne 1 ]; then
    printf '%s\n' 'usage: sh native/check-macos-sdk.sh SDK.tar.gz' >&2
    exit 2
fi
project=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
archive=$(python3 -c 'import pathlib, sys; print(pathlib.Path(sys.argv[1]).resolve(strict=True))' "$1")
(cd "$(dirname "$archive")" && shasum -a 256 --check "$(basename "$archive").sha256")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
sdk="$work/AILang SDK"
app="$work/внешнее приложение"
mkdir -p "$sdk" "$app/src" "$app/tests/арифметика" "$work/stages"
tar -xzf "$archive" -C "$sdk"
(cd "$sdk" && shasum -a 256 --check SHA256SUMS)

if [ "$(uname -s):$(uname -m)" != Darwin:arm64 ]; then
    printf '%s\n' 'Archive checks passed. Native macOS arm64 SDK execution NOT_RUN.'
    exit 77
fi

cd "$app"
cat > ailang.toml <<'TOML'
[package]
name = "sdk-client"
version = "0.1.0"
mode = "raw"
TOML
cat > src/main.ail <<'AILANG'
import { writeI64 } from "std/io";
const size = argument(1, 10000);
if (size !== 13 || memory[10006] !== 32) { fail(); }
writeI64(10100, 42);
write("\n");
AILANG
printf '%s\n' 'if (-7 % 3 !== -1) { fail(); }' > tests/арифметика/check.ail

cli="$sdk/ailang"
artifact=target/release/sdk-client
printf '42\n' > "$work/expected"
"$cli" targets > "$work/targets"
awk -F '\t' '$1 == "aarch64-apple-darwin" && $11 == "experimental" && $12 == "available" && $13 == "available" {
    found = 1
} END { exit !found }' "$work/targets"
"$cli" compile src/main.ail direct
./direct 'раз два' > "$work/direct"
cmp "$work/expected" "$work/direct"
"$cli" plan --release > "$work/plan"
python3 - "$work/plan" <<'PY'
import json
import sys
from pathlib import Path

plan = json.loads(Path(sys.argv[1]).read_text())
assert plan["host"] == plan["target"] == "aarch64-apple-darwin", plan
assert plan["steps"][-1]["outputs"][0].endswith("/target/release/sdk-client"), plan
PY
"$cli" build --release
shasum -a 256 "$artifact" > "$work/image.sha256"
inode=$(stat -f '%i' "$artifact")
"$cli" build --release
test "$(stat -f '%i' "$artifact")" = "$inode"
"$cli" run --release -- 'раз два' > "$work/run"
cmp "$work/expected" "$work/run"
"$cli" test --release > "$work/test" 2>&1
grep -Fxq 'PASS арифметика/check.ail' "$work/test"
grep -Fxq '1 passed, 0 failed' "$work/test"
"$sdk/ailang-fmt" script src/main.ail src/main.ail > "$work/formatted.ail"
"$sdk/ailang-fmt" script "$work/formatted.ail" src/main.ail > "$work/formatted-again.ail"
cmp "$work/formatted.ail" "$work/formatted-again.ail"
printf '%s\n' 'missingFunction();' >> src/main.ail
status=0
"$cli" build --release > "$work/rejected" 2>&1 || status=$?
test "$status" = 2
shasum -a 256 --check "$work/image.sha256"

ln -s "$sdk/stdlib" "$work/stages/stdlib"
manifest="$project/compiler/ailang.toml"
"$sdk/ailangc" --package --manifest-path "$manifest" -o "$work/stages/stage2"
"$work/stages/stage2" --package --manifest-path "$manifest" -o "$work/stages/stage3"
cmp "$work/stages/stage2" "$work/stages/stage3"
shasum -a 256 "$work/stages/stage2" "$work/stages/stage3"
printf '%s\n' 'Native macOS arm64 SDK passed compile, build, run, test, formatting and self-hosting.'

if [ -n "${AILANG_DARWIN_LIBFFI:-}" ]; then
    mkdir "$work/ffi"
    native="$sdk/stdlib/native"
    sh "$native/build-ffi.sh" --macos "$native/ffi.c" "$work/ffi/libailang-ffi.dylib"
    sh "$native/build-ffi.sh" --macos "$project/tests/native/ffi_fixture.cpp" "$work/ffi/libfixture.dylib" cpp
    for profile in debug release; do
        set --
        if [ "$profile" = release ]; then set -- --release; fi
        "$sdk/ailangc" --ffi "$project/tests/native/ffi.ail" -o "$work/ffi/program" "$@"
        "$work/ffi/program" "$work/ffi/libfixture.dylib" > "$work/ffi/output"
        python3 - "$work/ffi/output" <<'PY'
import sys
from pathlib import Path

expected = bytes(65 + i % 26 for i in range(22000)) + b"C++ finalizer\n"
assert Path(sys.argv[1]).read_bytes() == expected
PY
    done
    printf '%s\n' 'Native macOS arm64 C and C++ FFI passed in debug and release.'
fi
