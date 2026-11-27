#!/bin/sh
set -eu
if [ "$#" -ne 2 ]; then
    printf '%s\n' 'usage: sh native/check-windows-sdk.sh SDK.zip WINE64' >&2
    exit 2
fi
archive=$(realpath -e -- "$1")
runner=$(realpath -e -- "$(command -v "$2")")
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
