#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

cp "$compiler" "$work/ailangc"
cp -R stdlib "$work/stdlib"
cat >> "$work/stdlib/src/internal/buffers.ail" <<'AILANG'

export function testOwnedFile(path: Bytes) { return openOwned(valueHandle(path), 60); }
export function testFileDescriptor(token) { return readCell(liveResource(token, fileKind()) + 2); }
AILANG
cat > "$work/stdlib/src/object-test.ail" <<'AILANG'
export { attachResource, dropResources, objectNew, objectClass, objectInitialize, objectRead,
    objectWrite, objectDrop, testOwnedFile, testFileDescriptor } from "./internal/buffers.ail";
export { readCell } from "./internal/records.ail";
AILANG

printf 'object file\n' > "$work/fixture"
"$work/ailangc" tests/native/object-storage.ail -o "$work/test"
(cd "$work" && ./test > actual 2> error)
[ "$(cat "$work/actual")" = 'object block reuse, nested cleanup and stale handles ok' ]
[ ! -s "$work/error" ]
cat "$work/actual"
