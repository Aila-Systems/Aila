#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

printf '007:042:120:055\n\000' > "$work/packet.bin"
: > "$work/empty.bin"
"$compiler" tests/native/owned-bytes.ail -o "$work/packet"
[ "$(cd "$work" && ./packet)" = 'bounded packet ok' ]
"$compiler" tests/native/ownership.ail -o "$work/ownership"
[ "$(cd "$work" && ./ownership 2>ownership.err)" = 'ownership flow ok' ]
[ ! -s "$work/ownership.err" ]
"$compiler" --release tests/native/ownership.ail -o "$work/ownership-release"
[ "$(cd "$work" && ./ownership-release 2>ownership-release.err)" = 'ownership flow ok' ]
[ ! -s "$work/ownership-release.err" ]

printf '%s\n' 'const buffer = Buffer.bytes(0); write("stdin ownership ok");' | "$compiler" - -o "$work/stdin"
[ "$("$work/stdin")" = 'stdin ownership ok' ]
printf '%s\n' 'function relay(take file: File) -> File { return give file; }' |
    "$compiler" - -o "$work/relay"
"$compiler" --dependencies tests/native/owned-bytes.ail > "$work/dependencies"
tr '\000' '\n' < "$work/dependencies" > "$work/dependency-paths"
grep -q '/src/bytes\.ail$' "$work/dependency-paths"
grep -q '/src/internal/buffers\.ail$' "$work/dependency-paths"
grep -q '/src/internal/records\.ail$' "$work/dependency-paths"

cat > "$work/cleanup.ail" <<'AILANG'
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
AILANG
"$compiler" "$work/cleanup.ail" -o "$work/cleanup"
(cd "$work" && ./cleanup 2>cleanup.err)
grep -Fxq 'error closing an owned file during cleanup' "$work/cleanup.err"
"$compiler" --release "$work/cleanup.ail" -o "$work/cleanup-release"
(cd "$work" && ./cleanup-release 2>cleanup-release.err)
cmp "$work/cleanup.err" "$work/cleanup-release.err"

cat > "$work/allocation.ail" <<'AILANG'
import { byteLength, readBytes } from "std/bytes";
const path = Bytes("packet.bin");
try { readBytes(path, 3000000); fail(); } catch (error) { if (error !== -12) { throw error; } }
if (byteLength(readBytes(path, 256)) !== 17) { fail(); }
AILANG
"$compiler" "$work/allocation.ail" -o "$work/allocation"
(cd "$work" && ulimit -v 50000 && ./allocation)

reject() {
    diagnostic=$1
    cat > "$work/wrong.ail"
    status=0
    "$compiler" "$work/wrong.ail" -o "$work/invalid" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -e "$work/invalid" ]
    grep -Fq "$diagnostic" "$work/error"
}

reject 'TYPE013 Bytes constructor requires a string literal' <<'AILANG'
Bytes(6);
AILANG
reject "TYPE002 cannot expose 'i64' from 'Bytes'" <<'AILANG'
Bytes("secret") as i64;
AILANG
reject "TYPE001 expected 'i64', found 'Bytes'" <<'AILANG'
import { readBytes } from "std/bytes";
memory[42] = readBytes(Bytes("packet.bin"), 17);
AILANG
reject "unknown function 'bytesHandle'" <<'AILANG'
bytesHandle(6);
AILANG
reject "invalid standard library unit name 'std/internal/buffers'" <<'AILANG'
import { readBytes } from "std/internal/buffers";
AILANG
reject "unit does not export 'readCell'" <<'AILANG'
import { readCell } from "std/bytes";
AILANG
reject 'SCHEMA010 trace field requires a number or a published record' <<'AILANG'
record Wire schema "wire.packet" version 1 { payload @1: Bytes }
trace.write(Wire { payload: Bytes("secret") });
AILANG
reject 'OWN007 resource is not live on every path' <<'AILANG'
import { bufferLength, freeze } from "std/bytes";
const b = Buffer.bytes(16);
if (read() > 0) { freeze(give b); }
bufferLength(use b);
AILANG
grep -Fq 'note: resource transferred at' "$work/error"
reject 'OWN007 resource is not live on every path' <<'AILANG'
import { freeze } from "std/bytes";
const b = Buffer.bytes(16);
while (read() > 0) { freeze(give b); }
AILANG
reject 'OWN007 resource is not live on every path' <<'AILANG'
import { freeze, bufferLength } from "std/bytes";
function sink(take b: Buffer<Byte>) { throw 1; }
const b = Buffer.bytes(16);
try { sink(give b); } catch (e) { bufferLength(use b); }
AILANG
reject 'OWN005 resource appears twice in this call' <<'AILANG'
function pair(use a: Buffer<Byte>, take b: Buffer<Byte>) {}
const b = Buffer.bytes(4);
pair(use b, give b);
AILANG
reject 'OWN005 resource appears twice in this call' <<'AILANG'
function pair(use a: Buffer<Byte>, use b: Buffer<Byte>) {}
const b = Buffer.bytes(4);
pair(use b, use b);
AILANG
reject 'OWN003 cannot give a borrowed resource' <<'AILANG'
function escape(use b: Buffer<Byte>) -> Buffer<Byte> { return give b; }
AILANG
reject 'OWN004 cannot give a resource to itself' <<'AILANG'
let b = Buffer.bytes(4);
b = give b;
AILANG
reject 'OWN008 assignment can overwrite a live resource' <<'AILANG'
let b = Buffer.bytes(4);
b = Buffer.bytes(4);
AILANG
reject 'OWN008 assignment can overwrite a live resource' <<'AILANG'
function sink(take b: Buffer<Byte>) { throw 1; }
let b = Buffer.bytes(4);
try { sink(give b); } catch (e) { b = Buffer.bytes(4); }
AILANG
reject 'OWN002 this expression cannot accept an ownership marker' <<'AILANG'
function task(use b: Buffer<Byte>) {}
const b = Buffer.bytes(4);
const pending = spawn task(use b);
AILANG
reject 'OWN006 call must match the parameter' <<'AILANG'
import { freeze } from "std/bytes";
const b = Buffer.bytes(4);
freeze(use b);
AILANG
reject 'OWN001 a resource needs use or give' <<'AILANG'
const b = Buffer.bytes(4);
const alias = b;
AILANG
reject 'OWN012 a record field must be a value' <<'AILANG'
record FileEntry { file: File }
AILANG
reject "TYPE002 cannot expose 'i64' from 'File'" <<'AILANG'
import { openRead } from "std/bytes";
const f = openRead(Bytes("packet.bin"));
openRead(Bytes("packet.bin")) as i64;
AILANG
reject 'OWN001 a resource needs use or give' <<'AILANG'
File(3);
AILANG

# Run checks that need private handles with a separate copy of the SDK.
cp "$compiler" "$work/ailangc"
cp -R "$(realpath "$(dirname "$compiler")/stdlib")" "$work/stdlib"
cat tests/native/buffer-internals.ail >> "$work/stdlib/src/internal/buffers.ail"
printf '%s\n' 'export { checkBufferInternals } from "./internal/buffers.ail";' >> "$work/stdlib/src/bytes.ail"
cat > "$work/internals.ail" <<'AILANG'
import { checkBufferInternals } from "std/bytes";
checkBufferInternals(Bytes("packet.bin"));
AILANG
"$work/ailangc" "$work/internals.ail" -o "$work/internals"
[ "$(cd "$work" && ./internals)" = 'buffer internals ok' ]
"$work/ailangc" --release "$work/internals.ail" -o "$work/internals-release"
[ "$(cd "$work" && ./internals-release)" = 'buffer internals ok' ]

# A compatible SDK override can add effects to the checked byte routines.
sed -i '/^function bufferNew(capacity) {/a\    write("N");' \
    "$work/stdlib/src/internal/buffers.ail"
sed -i '/^export function appendByte(use buffer: Buffer<Byte>, byte: i64) {/a\    write("A");' \
    "$work/stdlib/src/internal/buffers.ail"
sed -i '/^export function bufferReadByte(token: i64, index: i64) -> i64 {/a\    write("R");' \
    "$work/stdlib/src/internal/buffers.ail"
sed -i '/^export function bufferLength(use buffer: Buffer<Byte>) {/a\    write("L");' \
    "$work/stdlib/src/internal/buffers.ail"
cat > "$work/byte-override.ail" <<'AILANG'
import { appendByte, bufferByteAt, bufferLength } from "std/bytes";
function access() {
    const buffer = Buffer.bytes(1);
    appendByte(use buffer, 42);
    if (bufferByteAt(use buffer, 0) !== 42 || bufferLength(use buffer) !== 1) { fail(); }
}
access();
access();
AILANG
"$work/ailangc" --release "$work/byte-override.ail" -o "$work/byte-override"
[ "$("$work/byte-override")" = 'NARLNARL' ]
printf '%s\n' 'Protected buffers, short file reads, owner lifetimes and slot generations verified.'
