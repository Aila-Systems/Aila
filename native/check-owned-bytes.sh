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
printf '%s\n' 'Protected buffers, short file reads, immutable bytes and slot generations verified.'
