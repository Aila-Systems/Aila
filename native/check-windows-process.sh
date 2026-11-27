#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ "$#" -ne 2 ]; then
    printf '%s\n' 'usage: sh native/check-windows-process.sh WIN64_BRIDGE WINE64' >&2
    exit 2
fi
bridge=$(realpath -e -- "$1")
runner=$(realpath -e -- "$(command -v "$2")")
compiler=$(realpath -e -- "${AILANGC:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
target=x86_64-pc-windows-msvc

cat > "$work/child.ail" <<'AILANG'
import { byteAt, byteLength, bytesFromCells } from "std/bytes";
import { fileClose, fileCreate } from "std/fs";
import { fileWriteAll } from "std/io";
import { processAddArgument, processExit, processInit, processSpawn, processWait } from "std/process";

function add(context, text: Bytes) {
    let index = 0;
    while (index < byteLength(text)) {
        memory[60000 + index] = byteAt(text, index);
        index = index + 1;
    }
    if (processAddArgument(context, 60000, index) !== 0) { fail(); }
}

const action = bytesFromCells(1000, argument(1, 1000));
if (action === Bytes("worker")) {
    copyBytes(12000, "ready.bin\0");
    const ready = fileCreate(12000);
    if (ready < 0 || fileClose(ready) !== 0 || linuxIo(31, 0, 1300, 0) !== 0) { fail(); }
    copyBytes(12000, "survived.bin\0");
    const survived = fileCreate(12000);
    if (survived < 0 || fileClose(survived) !== 0) { fail(); }
} else if (action === Bytes("group")) {
    const command = 20000;
    if (processInit(command) !== 0) { fail(); }
    add(command, Bytes("дочерняя программа.exe"));
    add(command, Bytes("worker"));
    const child = processSpawn(command, -1);
    if (child < 0 || processWait(child) !== 0) { fail(); }
} else {
    if (action !== Bytes("раз два")
        || bytesFromCells(2000, argument(2, 2000)) !== Bytes("a\"b\\")
        || argument(3, 3000) !== 0 || argument(4, 4000) !== -1) { fail(); }
    const size = copyBytes(5000, "аргументы ok\n");
    if (fileWriteAll(1, 5000, size) !== 0) { fail(); }
    processExit(7);
}
AILANG

cat > "$work/parent.ail" <<'AILANG'
import { byteAt, byteLength, bytesFromCells } from "std/bytes";
import { pathMode } from "std/fs";
import { processAddArgument, processCapture, processExitStatus, processInit, processReplace,
    processSpawnGroup, processStopGroup, processWait, processWaitFor } from "std/process";
import { monotonicMillis } from "std/time";

const command = 20000;
function add(context, text: Bytes) {
    let index = 0;
    while (index < byteLength(text)) {
        memory[60000 + index] = byteAt(text, index);
        index = index + 1;
    }
    if (processAddArgument(context, 60000, index) !== 0) { fail(); }
}

if (processInit(command) !== 0) { fail(); }
add(command, Bytes("дочерняя программа.exe"));
add(command, Bytes("раз два"));
add(command, Bytes("a\"b\\"));
add(command, Bytes(""));
if (argument(1, 10000) >= 0) { processReplace(command); fail(); }
const count = processCapture(command, 70000, 4096);
if (count < 0 || bytesFromCells(70000, count) !== Bytes("аргументы ok\n")
    || processExitStatus(command) !== 7) { fail(); }

if (processInit(command) !== 0) { fail(); }
add(command, Bytes("дочерняя программа.exe"));
add(command, Bytes("group"));
const child = processSpawnGroup(command, -1);
if (child <= 0) { fail(); }
copyBytes(10000, "ready.bin\0");
const start = monotonicMillis();
while (pathMode(10000) === -2 && monotonicMillis() - start < 3000) {
    if (linuxIo(31, 0, 10, 0) !== 0) { fail(); }
}
if (pathMode(10000) < 0 || processWaitFor(child, 40) !== -110
    || processStopGroup(child) !== 0 || processWait(child) !== 137) { fail(); }
if (linuxIo(31, 0, 1400, 0) !== 0) { fail(); }
copyBytes(10000, "survived.bin\0");
if (pathMode(10000) !== -2) { fail(); }
write("processes ok\n");
AILANG

for profile in debug release; do
    set --
    if [ "$profile" = release ]; then set -- --release; fi
    stage="$work/$profile"
    mkdir "$stage"
    cp "$bridge" "$stage/libailang-ffi.dll"
    "$compiler" --ffi --target "$target" "$work/child.ail" -o "$stage/дочерняя программа.exe" "$@"
    "$compiler" --ffi --target "$target" "$work/parent.ail" -o "$stage/parent.exe" "$@"
    (cd "$stage" && "$runner" ./parent.exe) > "$work/out"
    printf 'processes ok\n' > "$work/expected"
    cmp "$work/expected" "$work/out"
    status=0
    (cd "$stage" && "$runner" ./parent.exe replace) > "$work/out" || status=$?
    test "$status" = 7
    printf 'аргументы ok\n' > "$work/expected"
    cmp "$work/expected" "$work/out"
    printf 'Windows child IO, arguments and process groups passed in %s.\n' "$profile"
done
