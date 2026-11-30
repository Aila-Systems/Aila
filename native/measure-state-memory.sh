#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

cp "$compiler" "$work/ailac"
cp -LR "$(dirname "$compiler")/stdlib" "$work/stdlib"
cat >> "$work/stdlib/src/internal/state.aila" <<'AIL'

export function measureSharedCell(index) {
    const status = valueIo(61, 0, 0);
    if (status < 0) { throw status; }
    const result = sharedCell(index);
    valueIo(62, 0, 0);
    if (result < 0) { throw result; }
    return result;
}
AIL
cat >> "$work/stdlib/src/internal/records.aila" <<'AIL'

export function measurePrivateCells() { return readCell(0); }
export function measurePrivateCapacity() { return readCell(1); }
AIL
cat > "$work/stdlib/src/state-measure.aila" <<'AIL'
export { snapshotState, measureSharedCell as sharedCell } from "./internal/state.aila";
export { recordGet, reportNumber, measurePrivateCells as privateCells,
    measurePrivateCapacity as privateCapacity } from "./internal/records.aila";
AIL

"$work/ailac" native/measure-state-memory.aila -o "$work/worker"
printf 'Compiler SHA-256: %s\n' "$(sha256sum "$compiler" | cut -d ' ' -f 1)"
printf 'Worker SHA-256: %s\n' "$(sha256sum "$work/worker" | cut -d ' ' -f 1)"
printf '%s\n' '128 keys, 400000 generated events, the same worker per run; rollback every 257th write.'
python3 - "$work/worker" <<'PY'
import pathlib
import subprocess
import sys
import time

program = sys.argv[1]
print("mode\tevents\telapsed_s\tRSS_KiB\tHWM_KiB\tprivate_used_KiB\tprivate_capacity_KiB\t"
      "shared_used_cells\tshared_capacity_cells\ttransition_cells\tsnapshot_cells\trollbacks\tretained\tchecksum")
for mode, name in enumerate(("current", "retained", "read-only")):
    with subprocess.Popen([program, str(mode)], stdin=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as worker:
        start = time.monotonic()
        status = pathlib.Path(f"/proc/{worker.pid}/status")
        last = [0] * 128
        checksum = 0
        first_private = None
        try:
            for events in range(0, 400001, 50000):
                parts = worker.stderr.readline().split()
                if not parts or parts[0] != "S":
                    raise RuntimeError(f"{name}: worker did not report sample {events}: {parts}")
                count, rolled, saved, private, private_capacity, shared, shared_capacity, tx, copies, actual = map(int, parts[1:])
                elapsed = time.monotonic() - start
                proc = dict(line.split(":", 1) for line in status.read_text().splitlines())
                assert int(proc["Threads"]) == 1
                rss = int(proc["VmRSS"].split()[0])
                high_water = int(proc["VmHWM"].split()[0])
                worker.stdin.write("+")
                worker.stdin.flush()
                if mode < 2:
                    for event in range(max(1, events - 49999), events + 1):
                        if event % 257:
                            last[event % 128] = event
                        checksum += last[event % 128] * 17 % 100000
                if first_private is None:
                    first_private = private
                assert count == events and actual == checksum, (name, events, actual, checksum)
                assert rolled == (events // 257 if mode < 2 else 0)
                assert saved == (events // 1023 if mode == 1 else 0)
                assert private - first_private == tx + copies, (private, first_private, tx, copies)
                assert 0 < shared <= shared_capacity and private <= private_capacity
                print(f"{name}\t{events}\t{elapsed:.3f}\t{rss}\t{high_water}\t{private / 128:.1f}\t{private_capacity / 128:.1f}\t"
                      f"{shared}\t{shared_capacity}\t{tx}\t{copies}\t{rolled}\t{saved}\t{actual}", flush=True)
            remaining = worker.stderr.read()
            code = worker.wait(timeout=30)
            if code:
                raise RuntimeError(f"{name}: worker exited with {code}: {remaining}")
        finally:
            if worker.poll() is None:
                worker.kill()
PY
