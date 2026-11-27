#!/bin/sh
set -eu
case $# in
    1|2) ;;
    *) printf '%s\n' 'usage: sh native/check-macos-sdk.sh SDK.tar.gz [REPLAY_DIRECTORY]' >&2; exit 2 ;;
esac
project=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
archive=$(python3 -c 'import pathlib, sys; print(pathlib.Path(sys.argv[1]).resolve(strict=True))' "$1")
(cd "$(dirname "$archive")" && shasum -a 256 --check "$(basename "$archive").sha256")
replay=
if [ "$#" -eq 2 ]; then
    replay=$(CDPATH= cd -- "$2" && pwd -P)
    (cd "$replay" && shasum -a 256 --check SHA256SUMS)
    test -s "$replay/legacy.ailtr"
    test -x "$replay/debug/telemetry-normalizer"
    test -x "$replay/release/telemetry-normalizer"
fi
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

uname -smr
sw_vers
cat "$sdk/build-info.tsv"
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

pending=0
if [ -n "${AILANG_DARWIN_LIBFFI:-}" ]; then
    shasum -a 256 "$AILANG_DARWIN_LIBFFI/lib/libffi.a"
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

    ffi_app="$work/пакет FFI"
    cp -R "$project/native/fixtures/macos-ffi-sdk" "$ffi_app"
    cd "$ffi_app"
    mkdir tests
    cp src/main.ail tests/adapters.ail
    printf '%s\n' 'adapter passed' > "$work/ffi/expected"
    for profile in debug release; do
        set --
        if [ "$profile" = release ]; then set -- --release; fi
        if ! "$cli" test "$@" > "$work/ffi/test" 2>&1; then
            cat "$work/ffi/test" >&2
            exit 1
        fi
        grep -Fxq 'PASS adapters.ail' "$work/ffi/test"
        grep -Fxq '1 passed, 0 failed' "$work/ffi/test"
        "$cli" build "$@"
        "./target/$profile/darwin-ffi" > "$work/ffi/output"
        cmp "$work/ffi/expected" "$work/ffi/output"
        "$cli" run "$@" > "$work/ffi/output"
        cmp "$work/ffi/expected" "$work/ffi/output"
        printf 'Native macOS arm64 C and C++ FFI %s PASSED (raw and package adapters).\n' "$profile"
    done
else
    printf '%s\n' 'Native macOS arm64 FFI NOT_RUN. AILANG_DARWIN_LIBFFI is unset.'
    pending=77
fi

if [ -n "$replay" ]; then
    cat "$replay/build-info.json"
    python3 - "$replay" <<'PY'
from pathlib import Path
from subprocess import run
import hashlib
import sys

replay = Path(sys.argv[1])
trace = (replay / "legacy.ailtr").read_bytes()
for profile in ("debug", "release"):
    image = replay / profile / "telemetry-normalizer"
    for payload, expected in (
        (trace, (0, b"230 1\n", b"platform macos/aarch64\nmigration sensor.reading@1->2:toTenths\n"
                                   b"directive spelling: #[endif]\n")),
        (trace[:-1], (2, b"", b"platform macos/aarch64\nuncaught exception: -2001\n")),
    ):
        result = run([image], input=payload, capture_output=True, timeout=90)
        observed = (result.returncode, result.stdout, result.stderr)
        if observed != expected:
            raise SystemExit(f"macOS telemetry {profile} returned {observed!r}, expected {expected!r}")
    digest = hashlib.sha256(image.read_bytes()).hexdigest()
    print(f"Native macOS arm64 telemetry {profile} PASSED 2 cases, SHA-256 {digest}")
PY
else
    printf '%s\n' 'Native macOS arm64 telemetry NOT_RUN. Strict replay artifacts were not provided.'
    pending=77
fi

exit "$pending"
