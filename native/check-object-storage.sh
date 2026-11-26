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
export function testFreeObjectCells() {
    let slot = readCell(resourceFreeList(objectKind()));
    let cells = 0;
    while (slot > 0) {
        cells = cells + 11 + 3 * readCell(slot + 2);
        slot = readCell(slot);
    }
    return cells;
}
AILANG
cat > "$work/stdlib/src/object-test.ail" <<'AILANG'
export { attachResource, dropResources, objectNew, objectClass, objectInitialize, objectRead,
    objectWrite, objectDrop, testOwnedFile, testFileDescriptor, testFreeObjectCells } from "./internal/buffers.ail";
export { readCell, reportNumber } from "./internal/records.ail";
AILANG

printf 'object file\n' > "$work/fixture"
"$work/ailangc" tests/native/object-storage.ail -o "$work/test"
python3 - "$work" <<'PY'
from pathlib import Path
import subprocess
import sys

with subprocess.Popen(["./test"], cwd=sys.argv[1], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                      stderr=subprocess.PIPE, text=True) as process:
    proc = Path(f"/proc/{process.pid}")
    print("cycles live objects free object cells arena cursor cells open FDs RSS KiB")
    warm = None
    fd_peak = None
    try:
        for index, expected in enumerate([0, *range(0, 50001, 10000)]):
            events, live, free, arena = map(int, process.stderr.readline().split())
            descriptors = len(list((proc / "fd").iterdir()))
            stat = dict(line.split(":", 1) for line in (proc / "status").read_text().splitlines())
            rss = int(stat["VmRSS"].split()[0])
            assert events == expected
            if index == 0:
                assert live == 2 and free == 0
                fd_peak = descriptors
            elif warm is None:
                assert live == 0 and free > 0 and descriptors == fd_peak - 1
                warm = free, arena, descriptors
            else:
                assert live == 0 and (free, arena, descriptors) == warm
            print(events, live, free, arena, descriptors, rss)
            process.stdin.write("+")
            process.stdin.flush()
        output, errors = process.communicate(timeout=20)
        assert process.returncode == 0 and not errors, (process.returncode, errors)
        assert output == "object block reuse, nested cleanup and stale handles ok\n"
        print(output, end="")
    finally:
        if process.poll() is None:
            process.kill()
PY
