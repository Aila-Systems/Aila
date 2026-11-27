#!/bin/sh
set -eu
if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
    printf '%s\n' 'usage: sh native/check-windows-sdk.sh SDK.zip WINE64 [LLVM_MINGW]' >&2
    exit 2
fi
archive=$(realpath -e -- "$1")
runner=$(realpath -e -- "$(command -v "$2")")
toolchain=
if [ "$#" -eq 3 ]; then toolchain=$(realpath -e -- "$3"); fi
(cd "$(dirname -- "$archive")" && sha256sum --check "$(basename -- "$archive").sha256")
work=$(mktemp -d)
export WINEPREFIX="$work/prefix" WINEARCH=win64 WINEDEBUG=-all WINEDLLOVERRIDES='mscoree,mshtml=;winedbg.exe=d'
cleanup() {
    wineserver -k 2>/dev/null || true
    wineserver -w 2>/dev/null || true
    rm -rf -- "$work"
}
trap cleanup EXIT
"$runner" wineboot --init
wineserver -w

sdk="$WINEPREFIX/drive_c/AILang SDK"
app="$WINEPREFIX/drive_c/внешнее приложение"
mkdir -p "$sdk" "$app/src" "$app/tests/арифметика"
python3 -m zipfile -e "$archive" "$sdk"
(cd "$sdk" && sha256sum --check SHA256SUMS)
if [ -L "$WINEPREFIX/dosdevices/z:" ]; then unlink "$WINEPREFIX/dosdevices/z:"; fi
launcher='C:\AILang SDK\ailang.exe'
formatter='C:\AILang SDK\ailang-fmt.exe'

cat > "$app/ailang.toml" <<'TOML'
[package]
name = "sdk-client"
version = "0.1.0"
mode = "raw"
TOML
cat > "$app/src/main.ail" <<'AILANG'
import { writeI64 } from "std/io";
const size = argument(1, 10000);
if (size !== 13 || memory[10006] !== 32) { fail(); }
writeI64(10100, 42);
write("\n");
AILANG
printf '%s\n' 'if (-7 % 3 !== -1) { fail(); }' > "$app/tests/арифметика/check.ail"

cd "$app"
"$runner" "$launcher" targets > "$work/targets"
awk -F '\t' '$1 == "x86_64-pc-windows-msvc" && $12 == "available" && $13 == "available" { found = 1 } END { exit !found }' "$work/targets"
"$runner" "$launcher" compile src/main.ail direct.exe
"$runner" '.\direct.exe' 'раз два' > "$work/direct"
"$runner" "$launcher" plan --release > "$work/plan"
python3 - "$work/plan" <<'PY'
import json
import sys
from pathlib import Path

plan = json.loads(Path(sys.argv[1]).read_text())
assert plan["host"] == plan["target"] == "x86_64-pc-windows-msvc", plan
publish = plan["steps"][-1]
assert publish["tool"].lower().startswith("/c:/ailang sdk/"), publish
assert publish["outputs"][0].endswith("/target/release/sdk-client.exe"), publish
PY
"$runner" "$launcher" build --release > "$work/first-build" 2>&1 & first=$!
"$runner" "$launcher" build --release > "$work/second-build" 2>&1 & second=$!
if ! wait "$first" || ! wait "$second"; then
    cat "$work/first-build" "$work/second-build" >&2
    exit 1
fi
artifact=target/release/sdk-client.exe
inode=$(stat -c '%i' "$artifact")
sha256sum "$artifact" > "$work/image.sha256"
"$runner" "$launcher" build --release
test "$(stat -c '%i' "$artifact")" = "$inode"
"$runner" "$launcher" run --release -- 'раз два' > "$work/run"
printf '42\n' > "$work/expected"
cmp "$work/expected" "$work/direct"
cmp "$work/expected" "$work/run"
"$runner" "$launcher" test --release > "$work/tests" 2>&1
grep -Fxq 'PASS арифметика/check.ail' "$work/tests"
grep -Fxq '1 passed, 0 failed' "$work/tests"

"$runner" "$formatter" script src/main.ail src/main.ail > formatted.ail
test -s formatted.ail
"$runner" "$formatter" script formatted.ail src/main.ail > formatted-again.ail
cmp formatted.ail formatted-again.ail
printf '%s\n' 'import { missing } from "./absent.ail";' >> src/main.ail
status=0
"$runner" "$launcher" build --release > "$work/rejected-out" 2> "$work/rejected" || status=$?
test "$status" = 2
sha256sum --check "$work/image.sha256"
printf '%s\n' 'The Win64 SDK passed compile, plan, build, run, test, formatting and failed-build preservation in a fresh Wine prefix.'

if [ -z "$toolchain" ]; then exit 0; fi
ln -s "$toolchain" "$WINEPREFIX/dosdevices/d:"
export WINEPATH='D:\bin'
app="$WINEPREFIX/drive_c/приложение с адаптерами"
mkdir -p "$app/src" "$app/tests" "$app/нативный код"
cat > "$app/ailang.toml" <<'TOML'
[package]
name = "ffi-client"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes"]
[ffi]
bridge = "toolchain"
[ffi.adapters]
upper = { source = "нативный код/верх.c", library = "libupper.dll" }
suffix = { source = "нативный код/окончание.cpp", library = "libsuffix.dll" }
TOML
cat > "$app/нативный код/верх.c" <<'C'
#include <stddef.h>
#include <stdint.h>

__declspec(dllexport) int64_t ailang_bytes_v1(
    const uint8_t *input, size_t size, uint8_t *output, size_t capacity)
{
    if (size > capacity) return -28;
    for (size_t index = 0; index < size; index++)
        output[index] = (uint8_t)(input[index] - 'a' + 'A');
    return (int64_t)size;
}
C
cat > "$app/нативный код/окончание.cpp" <<'CPP'
#include <cstddef>
#include <cstdint>
#include "данные.hpp"

extern "C" __declspec(dllexport) std::int64_t ailang_bytes_v1(
    const std::uint8_t *, std::size_t, std::uint8_t *output, std::size_t capacity)
{
    if (capacity == 0) return -28;
    output[0] = suffix;
    return 1;
}
CPP
printf '%s\n' "constexpr char suffix = '!';" > "$app/нативный код/данные.hpp"
cat > "$app/src/main.ail" <<'AILANG'
import { freeze } from "std/bytes";
import { Arguments } from "std/cli";
import { callBytes } from "std/ffi-bytes";
const input = Bytes("abc");
const output = Buffer.bytes(4);
if (callBytes(Bytes("upper"), input, 0, 3, use output, 3) !== 3
    || callBytes(Bytes("suffix"), input, 0, 1, use output, 1) !== 1
    || freeze(give output) !== Bytes("ABC!")) { fail(); }
const args = new Arguments();
const first = args.get(1);
if (first.present()) {
    const second = args.get(2);
    const third = args.get(3);
    if (first.bytes() !== Bytes("раз два") || second.bytes() !== Bytes("")
        || third.bytes() !== Bytes("a\"b\\c")) { fail(); }
}
write("native adapters ok\n");
AILANG
cp "$app/src/main.ail" "$app/tests/adapters.ail"
cd "$app"
printf '%s\n' 'native adapters ok' > "$work/ffi-expected"
for profile in debug release; do
    set --
    if [ "$profile" = release ]; then set -- --release; fi
    if ! "$runner" "$launcher" test "$@" > "$work/ffi-test" 2>&1; then
        cat "$work/ffi-test" >&2
        exit 1
    fi
    grep -Fxq 'PASS adapters.ail' "$work/ffi-test"
    grep -Fxq '1 passed, 0 failed' "$work/ffi-test"
    if ! "$runner" "$launcher" build "$@" > "$work/ffi-build" 2>&1; then
        cat "$work/ffi-build" >&2
        exit 1
    fi
    artifact=target/$profile/ffi-client.exe
    test -f "$artifact" && test ! -L "$artifact"
    inode=$(stat -c '%i' "$artifact")
    "$runner" "$launcher" run "$@" -- 'раз два' '' 'a"b\c' > "$work/ffi-run"
    cmp "$work/ffi-expected" "$work/ffi-run"
    test "$(stat -c '%i' "$artifact")" = "$inode"
    entry=$(printf '.\\target\\%s\\ffi-client.exe' "$profile")
    "$runner" "$entry" 'раз два' '' 'a"b\c' > "$work/ffi-direct"
    cmp "$work/ffi-expected" "$work/ffi-direct"
    printf '%s\n' "Win64 C/C++ package build, direct execution, run and test passed in $profile."
done

bundle_image=$(python3 - "$artifact" <<'PY'
import sys
from pathlib import Path

entry = Path(sys.argv[1])
footer = entry.read_bytes()[-64:]
assert footer.startswith(b"AILB1\n")
print(entry.parent / footer[6:].split(b"\0", 1)[0].decode("ascii"))
PY
)
printf '%s\n' 'damaged program' > "$bundle_image"
"$runner" "$launcher" build --release > "$work/ffi-build" 2>&1
grep -Fxq 'rebuild: FFI program' "$work/ffi-build"
"$runner" '.\target\release\ffi-client.exe' > "$work/ffi-direct"
cmp "$work/ffi-expected" "$work/ffi-direct"

sha256sum "$artifact" > "$work/ffi-image.sha256"
printf '%s\n' '#error invalid adapter input' > "$app/нативный код/данные.hpp"
status=0
"$runner" "$launcher" build --release > "$work/ffi-build" 2>&1 || status=$?
test "$status" = 2
grep -Fq 'build FFI adapter failed' "$work/ffi-build"
sha256sum --check "$work/ffi-image.sha256"
"$runner" '.\target\release\ffi-client.exe' > "$work/ffi-direct"
cmp "$work/ffi-expected" "$work/ffi-direct"
