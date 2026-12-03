#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

printf '007:042:120:055\n\000' > "$work/packet.bin"
: > "$work/empty.bin"
"$compiler" tests/native/owned-bytes.aila -o "$work/packet"
[ "$(cd "$work" && ./packet)" = 'bounded packet ok' ]
"$compiler" tests/native/ownership.aila -o "$work/ownership"
[ "$(cd "$work" && ./ownership 2>ownership.err)" = 'ownership flow ok' ]
[ ! -s "$work/ownership.err" ]
"$compiler" --release tests/native/ownership.aila -o "$work/ownership-release"
[ "$(cd "$work" && ./ownership-release 2>ownership-release.err)" = 'ownership flow ok' ]
[ ! -s "$work/ownership-release.err" ]

printf '%s\n' 'const buffer = Buffer.bytes(0); write("stdin ownership ok");' | "$compiler" - -o "$work/stdin"
[ "$("$work/stdin")" = 'stdin ownership ok' ]
printf '%s\n' 'function relay(take file: File) -> File { return give file; }' |
    "$compiler" - -o "$work/relay"
"$compiler" --dependencies tests/native/owned-bytes.aila > "$work/dependencies"
tr '\000' '\n' < "$work/dependencies" > "$work/dependency-paths"
grep -q '/src/bytes\.aila$' "$work/dependency-paths"
grep -q '/src/internal/buffers\.aila$' "$work/dependency-paths"
grep -q '/src/internal/records\.aila$' "$work/dependency-paths"

cat > "$work/cleanup.aila" <<'AILA'
import { appendByte, openRead } from "std/bytes";
import { fileOpen, fileClose } from "std/fs";
copyBytes(1000, "packet.bin\0");
const fd = fileOpen(1000);
if (fd < 0 || fileClose(fd) !== 0) { fail(); }
try {
    const file = openRead(Bytes("packet.bin"));
    if (fileClose(fd) !== 0) { fail(); }
    const buffer = Buffer.bytes(1);
    appendByte(use buffer, 42);
    throw 79;
} catch (error) { if (error !== 79) { fail(); } }
AILA
"$compiler" "$work/cleanup.aila" -o "$work/cleanup"
(cd "$work" && ./cleanup 2>cleanup.err)
grep -Fxq 'error closing an owned file during cleanup' "$work/cleanup.err"
"$compiler" --release "$work/cleanup.aila" -o "$work/cleanup-release"
(cd "$work" && ./cleanup-release 2>cleanup-release.err)
cmp "$work/cleanup.err" "$work/cleanup-release.err"

# The requested buffer alone exceeds the process limit in both runtimes.
cat > "$work/allocation.aila" <<'AILA'
import { byteLength, readBytes } from "std/bytes";
const path = Bytes("packet.bin");
try { readBytes(path, 128 * 1024 * 1024); fail(); } catch (error) { if (error !== -12) { throw error; } }
if (byteLength(readBytes(path, 256)) !== 17) { fail(); }
AILA
"$compiler" "$work/allocation.aila" -o "$work/allocation"
(cd "$work" && ulimit -v 50000 && ./allocation)

reject() {
    diagnostic=$1
    cat > "$work/wrong.aila"
    status=0
    "$compiler" "$work/wrong.aila" -o "$work/invalid" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -e "$work/invalid" ]
    grep -Fq "$diagnostic" "$work/error"
}

reject 'TYPE013 Bytes constructor requires a string literal' <<'AILA'
Bytes(6);
AILA
reject "TYPE002 cannot expose 'i64' from 'Bytes'" <<'AILA'
Bytes("secret") as i64;
AILA
reject "TYPE001 expected 'i64', found 'Bytes'" <<'AILA'
import { readBytes } from "std/bytes";
memory[42] = readBytes(Bytes("packet.bin"), 17);
AILA
reject "unknown function 'bytesHandle'" <<'AILA'
bytesHandle(6);
AILA
reject "invalid standard library unit name 'std/internal/buffers'" <<'AILA'
import { readBytes } from "std/internal/buffers";
AILA
reject "unit does not export 'readCell'" <<'AILA'
import { readCell } from "std/bytes";
AILA
reject 'SCHEMA010 trace field requires a number or a published record' <<'AILA'
record Wire schema "wire.packet" version 1 { payload @1: Bytes }
trace.write(Wire { payload: Bytes("secret") });
AILA
reject 'OWN007 resource is not live on every path' <<'AILA'
import { bufferLength, freeze } from "std/bytes";
const b = Buffer.bytes(16);
if (read() > 0) { freeze(give b); }
bufferLength(use b);
AILA
grep -Fq 'note: resource transferred at' "$work/error"
reject 'OWN007 resource is not live on every path' <<'AILA'
import { freeze } from "std/bytes";
const b = Buffer.bytes(16);
while (read() > 0) { freeze(give b); }
AILA
reject 'OWN007 resource is not live on every path' <<'AILA'
import { freeze, bufferLength } from "std/bytes";
function sink(take b: Buffer<Byte>) { throw 1; }
const b = Buffer.bytes(16);
try { sink(give b); } catch (e) { bufferLength(use b); }
AILA
reject 'OWN005 resource appears twice in this call' <<'AILA'
function pair(use a: Buffer<Byte>, take b: Buffer<Byte>) {}
const b = Buffer.bytes(4);
pair(use b, give b);
AILA
reject 'OWN005 resource appears twice in this call' <<'AILA'
function pair(use a: Buffer<Byte>, use b: Buffer<Byte>) {}
const b = Buffer.bytes(4);
pair(use b, use b);
AILA
reject 'OWN003 cannot give a borrowed resource' <<'AILA'
function escape(use b: Buffer<Byte>) -> Buffer<Byte> { return give b; }
AILA
reject 'OWN004 cannot give a resource to itself' <<'AILA'
let b = Buffer.bytes(4);
b = give b;
AILA
reject 'OWN008 assignment can overwrite a live resource' <<'AILA'
let b = Buffer.bytes(4);
b = Buffer.bytes(4);
AILA
reject 'OWN008 assignment can overwrite a live resource' <<'AILA'
function sink(take b: Buffer<Byte>) { throw 1; }
let b = Buffer.bytes(4);
try { sink(give b); } catch (e) { b = Buffer.bytes(4); }
AILA
reject 'OWN002 this expression cannot accept an ownership marker' <<'AILA'
function task(use b: Buffer<Byte>) {}
const b = Buffer.bytes(4);
const pending = spawn task(use b);
AILA
reject 'OWN006 call must match the parameter' <<'AILA'
import { freeze } from "std/bytes";
const b = Buffer.bytes(4);
freeze(use b);
AILA
reject 'OWN001 a resource needs use or give' <<'AILA'
const b = Buffer.bytes(4);
const alias = b;
AILA
reject 'OWN012 a record field must be a value' <<'AILA'
record FileEntry { file: File }
AILA
reject "TYPE002 cannot expose 'i64' from 'File'" <<'AILA'
import { openRead } from "std/bytes";
const f = openRead(Bytes("packet.bin"));
openRead(Bytes("packet.bin")) as i64;
AILA
reject 'OWN001 a resource needs use or give' <<'AILA'
File(3);
AILA

# Run checks that need private handles with a separate copy of the SDK.
cp "$compiler" "$work/ailac"
cp -R "$(realpath "$(dirname "$compiler")/stdlib")" "$work/stdlib"
cat tests/native/buffer-internals.aila >> "$work/stdlib/src/internal/buffers.aila"
printf '%s\n' 'export { checkBufferInternals } from "./internal/buffers.aila";' >> "$work/stdlib/src/bytes.aila"
cat > "$work/internals.aila" <<'AILA'
import { checkBufferInternals } from "std/bytes";
checkBufferInternals(Bytes("packet.bin"));
AILA
"$work/ailac" "$work/internals.aila" -o "$work/internals"
[ "$(cd "$work" && ./internals)" = 'buffer internals ok' ]
"$work/ailac" --release "$work/internals.aila" -o "$work/internals-release"
[ "$(cd "$work" && ./internals-release)" = 'buffer internals ok' ]

# A compatible SDK override can add effects to the checked byte routines.
sed -i '/^function bufferNew(capacity) {/a\    write("N");' \
    "$work/stdlib/src/internal/buffers.aila"
sed -i '/^export function appendByte(use buffer: Buffer<Byte>, byte: i64) {/a\    write("A");' \
    "$work/stdlib/src/internal/buffers.aila"
sed -i '/^export function bufferReadByte(token: i64, index: i64) -> i64 {/a\    write("R");' \
    "$work/stdlib/src/internal/buffers.aila"
sed -i '/^export function bufferLength(use buffer: Buffer<Byte>) {/a\    write("L");' \
    "$work/stdlib/src/internal/buffers.aila"
cat > "$work/byte-override.aila" <<'AILA'
import { appendByte, bufferByteAt, bufferLength } from "std/bytes";
function access() {
    const buffer = Buffer.bytes(1);
    appendByte(use buffer, 42);
    if (bufferByteAt(use buffer, 0) !== 42 || bufferLength(use buffer) !== 1) { fail(); }
}
access();
access();
AILA
"$work/ailac" --release "$work/byte-override.aila" -o "$work/byte-override"
[ "$("$work/byte-override")" = 'NARLNARL' ]
printf '%s\n' 'Protected buffers, short file reads, owner lifetimes and slot generations verified.'
