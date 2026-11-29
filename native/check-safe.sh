#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=$PWD
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

reject() {
    error=$1
    shift
    status=0
    "$compiler" "$@" > "$work/out" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    grep -Fq "$error" "$work/error"
    [ ! -e "$work/rejected" ]
}

cat > "$work/raw.ail" <<'AILANG'
memory[0] = 42;
if (memory[0] !== 42) { fail(); }
AILANG
"$compiler" "$work/raw.ail" -o "$work/raw"
"$work/raw"
reject "SAFE001 raw operation is unavailable in safe mode 'memory'" --safe "$work/raw.ail" -o "$work/rejected"

cat > "$work/read.ail" <<'AILANG'
const value = memory[42];
AILANG
reject "SAFE001 raw operation is unavailable in safe mode 'memory'" --safe --check "$work/read.ail"

cat > "$work/direct.ail" <<'AILANG'
atomicAdd(0, 1);
AILANG
reject "SAFE001 raw operation is unavailable in safe mode 'atomicAdd'" --safe --check "$work/direct.ail"

cat > "$work/main.ail" <<'AILANG'
import { helper } from "./wrapper.ail";
helper();
AILANG
cat > "$work/wrapper.ail" <<'AILANG'
import { raw } from "./low.ail";
export function helper() { return raw(); }
AILANG
cat > "$work/low.ail" <<'AILANG'
export function raw() { return linuxIo(7, -1); }
AILANG
reject "SAFE001 raw operation is unavailable in safe mode 'linuxIo'" --safe "$work/main.ail" -o "$work/rejected"
grep -Fq "$work/low.ail:1:" "$work/error"

cat > "$work/low.ail" <<'AILANG'
export { ffiPointer as raw } from "std/ffi";
AILANG
reject "SAFE002 standard library export has no safe interface 'ffiPointer'" --safe --check "$work/main.ail"
printf '%s\n' 'import { bytesFromCells } from "std/bytes";' > "$work/raw-bytes.ail"
reject "SAFE002 standard library export has no safe interface 'bytesFromCells'" --safe --check "$work/raw-bytes.ail"

printf 'AILCORE' > "$work/legacy.alc"
printf '%s\n' 'import { raw } from "./legacy.alc"; raw();' > "$work/core.ail"
reject 'expected a relative .ail source path' --safe "$work/core.ail" -o "$work/rejected"
reject 'SAFE004 safe compilation rejects the raw FFI bridge' --safe --ffi "$work/raw.ail" -o "$work/rejected"

cat > "$work/values.ail" <<'AILANG'
import { appendBytes, bufferByteAt, bufferLength, byteAt, clearBuffer, findByte, freeze, setBufferByte } from "std/bytes";
record Cell { value: i64 }
state Cells[i64]: Cell;
const buffer = Buffer.bytes(1);
appendBytes(use buffer, Bytes("A"));
if (bufferByteAt(use buffer, 0) !== 65) { fail(); }
clearBuffer(use buffer);
if (bufferLength(use buffer) !== 0) { fail(); }
try { bufferByteAt(use buffer, 0); fail(); }
catch (error) { if (error !== -2101) { throw error; } }
appendBytes(use buffer, Bytes("P"));
try { setBufferByte(use buffer, 0, 256); fail(); }
catch (error) { if (error !== -22) { throw error; } }
if (bufferByteAt(use buffer, 0) !== 80) { fail(); }
setBufferByte(use buffer, 0, 81);
const bytes = freeze(give buffer);
if (findByte(bytes, 81, 0) !== 0 || findByte(bytes, 81, 1) !== -1) { fail(); }
Cells.seed(0, Cell { value: byteAt(bytes, 0) });
if (Cells[0].value !== 81) { fail(); }
AILANG
"$compiler" --safe "$work/values.ail" -o "$work/values"
"$work/values"

for profile in '' --release; do
    for suite in string collections string-map json-writer calendar float binary byte-span-append; do
        "$compiler" --safe ${profile:+"$profile"} "stdlib/tests/$suite.ail" -o "$work/sdk-test"
        "$work/sdk-test"
    done
done

streams=$work/streams
mkdir -p "$streams/src" "$streams/tests/fixtures"
cp stdlib/tests/stream.ail "$streams/src/main.ail"
cp stdlib/tests/fixtures/owned-file.txt "$streams/tests/fixtures/"
cat > "$streams/ailang.toml" <<'TOML'
[package]
name = "typed-streams"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/bytes"]
TOML
reject "SAFE003 adapter must be named in [package].trusted-adapters 'std/socket'" \
    --check --manifest-path "$streams/ailang.toml"
sed -i 's/\["std\/bytes"\]/["std\/bytes", "std\/socket"]/' "$streams/ailang.toml"
for profile in '' --release; do
    "$compiler" --manifest-path "$streams/ailang.toml" ${profile:+"$profile"} -o "$streams/program"
    (cd "$streams" && ./program)
done

mkdir -p "$work/root/src" "$work/dependency/src"
cat > "$work/root/ailang.toml" <<'TOML'
[package]
name = "checked-root"
version = "0.1.0"
mode = "safe"
[dependencies]
helper = { path = "../dependency" }
TOML
cat > "$work/dependency/ailang.toml" <<'TOML'
[package]
name = "helper"
version = "0.1.0"
mode = "raw"
trusted-adapters = ["std/bytes"]
TOML
printf '%s\n' 'import { readInput } from "helper"; const packet = readInput();' > "$work/root/src/main.ail"
cat > "$work/dependency/src/lib.ail" <<'AILANG'
import { readBytes } from "std/bytes";
export function readInput() -> Bytes { return readBytes(Bytes("packet.bin"), 4); }
AILANG
reject "SAFE003 adapter must be named in [package].trusted-adapters 'std/bytes'" --check --manifest-path "$work/root/ailang.toml"
printf '%s\n' 'export function readInput() { return memory[0]; }' > "$work/dependency/src/lib.ail"
reject "SAFE001 raw operation is unavailable in safe mode 'memory'" --check --manifest-path "$work/root/ailang.toml"
grep -Fq "$work/dependency/src/lib.ail:1:" "$work/error"

mkdir -p "$work/package/src"
cat > "$work/package/src/main.ail" <<'AILANG'
import { appendBytes, bufferLength, close, freeze, openAppend, openCreate, openRead, openReadFollowing, readBytes, readInto, sync,
    writeBuffer, writeBytes } from "std/bytes";
const file = openRead(Bytes("packet.bin"));
const buffer = Buffer.bytes(4);
const neighbor = Buffer.bytes(1);
appendBytes(use neighbor, Bytes("z"));
try { readInto(use file, use buffer, 5); fail(); }
catch (error) { if (error !== -2101) { throw error; } }
if (bufferLength(use buffer) !== 0 || freeze(give neighbor) !== Bytes("z")) { fail(); }
if (readInto(use file, use buffer, 4) !== 4 || freeze(give buffer) !== Bytes("abcd")) { fail(); }
if (close(give file) !== 0) { fail(); }
try { const existing = openCreate(Bytes("packet.bin")); fail(); }
catch (error) { if (error !== -17) { throw error; } }
const followed = openReadFollowing(Bytes("packet-link.bin"));
const data = Buffer.bytes(4);
if (readInto(use followed, use data, 4) !== 4 || freeze(give data) !== Bytes("abcd")
    || close(give followed) !== 0) { fail(); }
const output = openAppend(Bytes("log.bin"));
const line = Bytes("[ok]");
try { writeBytes(use output, line, 1, 4); fail(); }
catch (error) { if (error !== -2101) { throw error; } }
if (writeBytes(use output, line, 4, 0) !== 0) { fail(); }
const staged = Buffer.bytes(4);
appendBytes(use staged, line);
try { writeBuffer(use output, use staged, 1, 4); fail(); }
catch (error) { if (error !== -2101) { throw error; } }
if (writeBuffer(use output, use staged, 1, 2) !== 2 || sync(use output) !== 0 || close(give output) !== 0) { fail(); }
if (readBytes(Bytes("log.bin"), 16) !== Bytes("ok")) { fail(); }
write("safe file adapter ok\n");
AILANG
printf abcd > "$work/package/packet.bin"
ln -s packet.bin "$work/package/packet-link.bin"
printf ok > "$work/package/expected.log"
manifest=$work/package/ailang.toml
cat > "$manifest" <<'TOML'
[package]
name = "typed-files"
version = "0.1.0"
mode = "safe"
TOML
reject "SAFE003 adapter must be named in [package].trusted-adapters 'std/bytes'" --check --manifest-path "$manifest"
printf 'trusted-adapters = ["std/bytes"]\n' >> "$manifest"
AILANGC="$compiler" "$project/native/ailang" build --manifest-path "$manifest" 2> "$work/build.err"
grep -Fxq 'Trusted adapter: std/bytes' "$work/build.err"
"$compiler" --adapters --manifest-path "$manifest" > "$work/adapters"
[ "$(cat "$work/adapters")" = 'std/bytes' ]
[ "$(cd "$work/package" && ./target/debug/typed-files)" = 'safe file adapter ok' ]
cmp "$work/package/log.bin" "$work/package/expected.log"

cp "$work/raw.ail" "$work/package/src/main.ail"
status=0
AILANGC="$compiler" "$project/native/ailang" build --manifest-path "$manifest" > "$work/out" 2> "$work/error" || status=$?
[ "$status" = 2 ]
grep -Fq 'SAFE001 raw operation is unavailable in safe mode' "$work/error"
(cd "$work/package" && : > log.bin && ./target/debug/typed-files) > "$work/retained"
grep -Fxq 'safe file adapter ok' "$work/retained"

sed -i 's/mode = "safe"/mode = "raw"/' "$manifest"
AILANGC="$compiler" "$project/native/ailang" build --manifest-path "$manifest"
"$work/package/target/debug/typed-files"
printf '%s\n' 'Safe source graph, adapter authorization and checked file range verified.'
