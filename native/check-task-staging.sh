#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

cp "$compiler" "$work/ailangc"
cp -R "$(realpath "$(dirname "$compiler")/stdlib")" "$work/stdlib"
cat >> "$work/stdlib/src/internal/buffers.ail" <<'AILANG'

export function receivedValueForTest(value) -> Bytes {
    if (recordGet(value, 0) !== 42) { fail(); }
    return bytesHandle(recordGet(value, 1));
}
export function returnValueForTest(value: Bytes) {
    const result = recordNew(2);
    recordInitialize(result, 0, 42, false);
    recordInitialize(result, 1, valueHandle(value), true);
    return result;
}
export function bufferArgsForTest(use buffer: Buffer<Byte>) {
    const args = recordNew(1);
    recordInitialize(args, 0, resourceHandle(use buffer), false);
    return args;
}
export function fileArgsForTest(use file: File) {
    const args = recordNew(1);
    recordInitialize(args, 0, resourceHandle(use file), false);
    return args;
}
export function mixedArgsForTest(use buffer: Buffer<Byte>, use file: File, value: Bytes) {
    const args = recordNew(3);
    recordInitialize(args, 0, resourceHandle(use buffer), false);
    recordInitialize(args, 1, resourceHandle(use file), false);
    const nested = recordNew(2);
    recordInitialize(nested, 0, 42, false);
    recordInitialize(nested, 1, valueHandle(value), true);
    recordInitialize(args, 2, nested, true);
    return args;
}
export function bufferForTest(token) -> Bytes { return bytesHandle(snapshotBuffer(token)); }
export function fileDescriptorForTest(use file: File) {
    return readCell(liveResource(resourceHandle(use file), fileKind()) + 2);
}
AILANG
cat > "$work/stdlib/src/task-test.ail" <<'AILANG'
export { bufferArgsForTest, fileArgsForTest, mixedArgsForTest, receivedValueForTest, returnValueForTest, bufferForTest,
    fileDescriptorForTest, prepareTaskArguments, commitTaskArguments } from "./internal/buffers.ail";
export { recordNew, recordGet, discardTaskStaging, signalStagedTask, awaitTaskResult, copyTaskValue } from "./internal/records.ail";
AILANG

printf %s 'file data' > "$work/file"
cat > "$work/test.ail" <<'AILANG'
import { appendBytes, close, freeze, openRead, readInto } from "std/bytes";
import { bufferArgsForTest, fileArgsForTest, mixedArgsForTest, receivedValueForTest, returnValueForTest,
    bufferForTest, fileDescriptorForTest, prepareTaskArguments, commitTaskArguments, recordNew, recordGet,
    discardTaskStaging, signalStagedTask, awaitTaskResult, copyTaskValue } from "std/task-test";

function never() { throw 97; }
function longValue() -> Bytes {
    const value = Buffer.bytes(65);
    appendBytes(use value, Bytes("0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdefg"));
    return freeze(give value);
}
function returnValue() { return returnValueForTest(longValue()); }
function returnOtherValue() { return returnValueForTest(Bytes("second")); }

function consume(buffer, file, data) {
    if (atomicAdd(0, 0) !== 1 || bufferForTest(buffer) !== Bytes("buffer")
        || receivedValueForTest(data) !== longValue()) { fail(); }
    atomicAdd(0, 1);
    throw 77; // the startup frame must release the inherited file and buffer
}

function settleReadyWorkers() {
    let index = 0;
    while (index < 64) {
        const task = spawn never();
        memory[420 + index] = task;
        index = index + 1;
    }
    const buffer = Buffer.bytes(4096);
    appendBytes(use buffer, Bytes("keep"));
    const args = bufferArgsForTest(use buffer);
    const staged = prepareTaskArguments(args, 1);
    try { commitTaskArguments(0, args, 1); fail(); }
    catch (error) { if (error !== -22) { throw error; } }
    try { spawn consume(recordGet(staged, 0), 0, 0); fail(); }
    catch (error) { if (error !== -11) { throw error; } }
    discardTaskStaging();
    if (freeze(give buffer) !== Bytes("keep")) { fail(); }
    index = 0;
    while (index < 64) {
        try { join(memory[420 + index]); fail(); }
        catch (error) { if (error !== 97) { throw error; } }
        index = index + 1;
    }
}

settleReadyWorkers();
const original = openRead(Bytes("file"));
const stagedFile = prepareTaskArguments(fileArgsForTest(use original), 2);
const cancelled = spawn consume(0, recordGet(stagedFile, 0), 0);
signalStagedTask(cancelled, 3);
try { join(cancelled); fail(); } catch (error) { if (error !== -125) { throw error; } }
const prefix = Buffer.bytes(4);
if (readInto(use original, use prefix, 4) !== 4 || freeze(give prefix) !== Bytes("file")) { fail(); }
if (close(give original) !== 0) { fail(); }

const buffer = Buffer.bytes(4096);
appendBytes(use buffer, Bytes("buffer"));
const file = openRead(Bytes("file"));
const fd = fileDescriptorForTest(use file);
const args = mixedArgsForTest(use buffer, use file, longValue());
const staged = prepareTaskArguments(args, 209); // buffer, file, immutable record
const task = spawn consume(recordGet(staged, 0), recordGet(staged, 1), recordGet(staged, 2));
atomicAdd(0, 1);
commitTaskArguments(task, args, 209);
try { signalStagedTask(task, 2); fail(); } catch (error) { if (error !== -22) { throw error; } }
if (awaitTaskResult(task) !== 1) { fail(); }
try { join(task); fail(); } catch (error) { if (error !== 77) { throw error; } }
if (atomicAdd(0, 0) !== 2 || linuxIo(7, fd, 0, 0) !== -9) { fail(); }
try { join(task); fail(); } catch (error) { if (error !== -22) { throw error; } }

const noArgs = recordNew(0);
prepareTaskArguments(noArgs, 0);
const returning = spawn returnValue();
try { awaitTaskResult(returning); fail(); } catch (error) { if (error !== -22) { throw error; } }
commitTaskArguments(returning, noArgs, 0);
prepareTaskArguments(noArgs, 0);
const other = spawn returnOtherValue();
commitTaskArguments(other, noArgs, 0);
if (awaitTaskResult(other) !== 0) { fail(); }
const otherResult = copyTaskValue(other);
join(other);
if (awaitTaskResult(returning) !== 0) { fail(); }
const result = copyTaskValue(returning);
join(returning);
if (receivedValueForTest(result) !== longValue() || receivedValueForTest(otherResult) !== Bytes("second")) { fail(); }
try { copyTaskValue(returning); fail(); } catch (error) { if (error !== -22) { throw error; } }
write("task staging ok\n");
AILANG
"$work/ailangc" "$work/test.ail" -o "$work/test"
[ "$(cd "$work" && timeout 15 ./test)" = 'task staging ok' ]
printf '%s\n' 'Native task staging, launch failure, cancellation, exception cleanup and returned values verified.'
