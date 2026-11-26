#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=$PWD
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

events=200000
printf 'Compiler SHA-256: %s\n' "$(sha256sum "$compiler" | cut -d ' ' -f 1)"
printf 'Host: %s\n' "$(uname -smr)"
. /etc/os-release
printf 'Distribution: %s\n' "$PRETTY_NAME"
LC_ALL=C lscpu | awk '/^(CPU\(s\)|Model name):/'
head -n 1 /proc/meminfo
test ! -r /sys/fs/cgroup/cpu.max || cat /sys/fs/cgroup/cpu.max
test ! -r /sys/fs/cgroup/memory.max || cat /sys/fs/cgroup/memory.max
/usr/bin/time --version | head -n 1
printf '%s\n' 'Build: AILANGC=compiler native/ailang build --release --manifest-path $keys/$mode/ailang.toml'
printf '%s\n' 'Run: /usr/bin/time -f "%e %M" ./$mode/target/release/ownership-$mode (from the corpus directory)'
printf '%s\n' 'Order: raw buffer frozen record safe; reverse on trial 2. Sweeps omit the intermediate stages.'
printf '%s\n' 'Variants: mutable buffer, freeze to Bytes, construct Packet, publish transition to Latest.'

for vehicles in 16 128 256; do
    case $vehicles in
        128) modes='raw buffer frozen record safe'; reverse='safe record frozen buffer raw' ;;
        *) modes='raw safe'; reverse='safe raw' ;;
    esac
    python3 - "$work" "$events" "$vehicles" $modes <<'PY'
import pathlib
import struct
import sys

root = pathlib.Path(sys.argv[1]) / sys.argv[3]
events = int(sys.argv[2])
keys = int(sys.argv[3])
root.mkdir()
latest = [(0, 0)] * keys
checksum = 0
with (root / "packets.bin").open("wb") as output:
    for index in range(events):
        key = index % keys
        tick = index // keys + 1
        measured = tick - 2 if tick % 4 == 0 else tick
        position = index * 17 % 100000
        output.write(struct.pack("<BQQ", key, measured, position))
        if measured > latest[key][0]:
            latest[key] = measured, position
        checksum += latest[key][1]
if keys == 128:
    assert checksum == 10014474080
(root / "expected").write_text(f"{events} {checksum}\n")

show_result = """
function writeNumber(value) {
    if (value >= 10) { writeNumber(value / 10); }
    write(48 + value % 10);
}

writeNumber(events);
write(" ");
writeNumber(checksum);
write("\\n");
"""

raw = """
import { fileOpen, fileClose, fileRead } from "std/fs";

function nextPacket(input) {
    let length = fileRead(input, 1024, 17);
    if (length < 0) { throw length; }
    if (length === 0) { return false; }
    while (length < 17) {
        const extra = fileRead(input, 1024 + length, 17 - length);
        if (extra <= 0) { fail(); }
        length = length + extra;
    }
    return true;
}

function word(start) {
    let index = start + 8;
    let result = 0;
    while (index > start) {
        index = index - 1;
        result = result * 256 + memory[1024 + index];
    }
    return result;
}

copyBytes(1000, "packets.bin\\0");
const input = fileOpen(1000);
if (input < 0) { throw input; }
let events = 0;
let checksum = 0;
while (nextPacket(input)) {
    const id = memory[1024];
    const measured = word(1);
    const x = word(9);
    if (measured > memory[id]) {
        memory[id] = measured;
        memory[KEYS + id] = x;
    }
    checksum = checksum + memory[KEYS + id];
    events = events + 1;
}
if (fileClose(input) !== 0) { fail(); }
"""
safe_setup = """
import { appendByte, bufferByteAt, bufferI64, byteAt, close, freeze, openRead, readInto,
    setBufferI64 } from "std/bytes";

function nextPacket(use input: File, use buffer: Buffer<Byte>) {
    let length = readInto(use input, use buffer, 17);
    if (length === 0) { return false; }
    while (length < 17) {
        const extra = readInto(use input, use buffer, 17 - length);
        if (extra === 0) { fail(); }
        length = length + extra;
    }
    return true;
}

function word(PACKET_PARAMETER, start) {
    let index = start + 8;
    let result = 0;
    while (index > start) {
        index = index - 1;
        result = result * 256 + PACKET_BYTE(index);
    }
    return result;
}
"""
records = """
id Vehicle;
type MeasuredAt = distinct i64;
record Packet { id: Vehicle, measured: MeasuredAt, x: i64 }
"""
transaction = """
record Position { measured: MeasuredAt, x: i64 }
state Latest[Vehicle]: Position;

transition accept(packet: Packet) reads Latest[packet.id] writes Latest[packet.id].{measured, x} {
    change Latest[packet.id] as position {
        if (packet.measured > position.measured) {
            position.measured = packet.measured;
            position.x = packet.x;
        }
    }
}

let vehicle = 0;
while (vehicle < KEYS) {
    Latest.seed(Vehicle(vehicle), Position { measured: MeasuredAt(0), x: 0 });
    vehicle = vehicle + 1;
}
"""
plain_table = """
const latest = Buffer.bytes(KEYS * 16);
let offset = 0;
while (offset < KEYS * 16) {
    appendByte(use latest, 0);
    offset = offset + 1;
}
"""
event_loop = """
const input = openRead(Bytes("packets.bin"));
let events = 0;
let checksum = 0;
while (true) {
    const buffer = Buffer.bytes(17);
    if (!nextPacket(use input, use buffer)) { break; }
"""
plain_accept = """
    const offset = id * 16;
    if (measured > bufferI64(use latest, offset)) {
        setBufferI64(use latest, offset, measured);
        setBufferI64(use latest, offset + 8, x);
    }
    checksum = checksum + bufferI64(use latest, offset + 8);
"""
tail = """
    events = events + 1;
}
if (close(give input) !== 0) { fail(); }
"""

for variant in sys.argv[4:]:
    package = root / variant
    (package / "src").mkdir(parents=True)
    mode = "raw" if variant == "raw" else "safe"
    manifest = f'[package]\nname = "ownership-{variant}"\nversion = "0.1.0"\nmode = "{mode}"\n'
    program = raw
    if mode == "safe":
        manifest += 'trusted-adapters = ["std/bytes"]\n'
        buffer = variant == "buffer"
        parameter = "use packet: Buffer<Byte>" if buffer else "packet: Bytes"
        read_byte = "bufferByteAt(use packet, index)" if buffer else "byteAt(packet, index)"
        program = safe_setup.replace("PACKET_PARAMETER", parameter).replace("PACKET_BYTE(index)", read_byte)
        if variant in ("record", "safe"):
            program += records
        program += transaction if variant == "safe" else plain_table
        program += event_loop
        if buffer:
            program += """    const id = bufferByteAt(use buffer, 0);
    const measured = word(use buffer, 1);
    const x = word(use buffer, 9);
"""
        else:
            program += """    const bytes = freeze(give buffer);
    const key = byteAt(bytes, 0);
    const tick = word(bytes, 1);
    const coordinate = word(bytes, 9);
"""
            if variant in ("record", "safe"):
                program += "    const packet = Packet { id: Vehicle(key), measured: MeasuredAt(tick), x: coordinate };\n"
            if variant == "record":
                program += "    const id = packet.id as i64;\n    const measured = packet.measured as i64;\n    const x = packet.x;\n"
            elif variant == "frozen":
                program += "    const id = key;\n    const measured = tick;\n    const x = coordinate;\n"
        if variant == "safe":
            program += "    accept(packet);\n    checksum = checksum + Latest[packet.id].x;\n"
        else:
            program += plain_accept
        program += tail
    (package / "ailang.toml").write_text(manifest)
    (package / "src/main.ail").write_text(program.replace("KEYS", str(keys)) + show_result)
PY
    cd "$work/$vehicles"
    printf '\nKeys: %s\nInput: %s packets, 17 bytes per packet, 1 worker (main)\n' "$vehicles" "$events"
    printf 'Input SHA-256: %s\n' "$(sha256sum packets.bin | cut -d ' ' -f 1)"
    printf 'Expected output: %s\n' "$(cat expected)"
    for mode in $modes; do
        AILANGC="$compiler" "$project/native/ailang" build --release --manifest-path "$mode/ailang.toml"
        sha256sum "$mode/target/release/ownership-$mode"
    done
    for trial in 1 2 3; do
        order=$modes
        if [ "$trial" = 2 ]; then order=$reverse; fi
        for mode in $order; do
            /usr/bin/time -f '%e %M' -o "$mode.$trial" "./$mode/target/release/ownership-$mode" > "$mode.output"
            cmp expected "$mode.output"
        done
    done
    python3 - "$events" $modes <<'PY'
import pathlib
import statistics
import sys

events = int(sys.argv[1])
print("Mode\tTime per run (s)\tMedian packets/s\tPeak RSS per run (KiB)")
for mode in sys.argv[2:]:
    rows = [pathlib.Path(f"{mode}.{trial}").read_text().split() for trial in (1, 2, 3)]
    elapsed = statistics.median(float(row[0]) for row in rows)
    throughput = str(round(events / elapsed)) if elapsed else "below timer resolution"
    print(f"{mode}\t{', '.join(row[0] for row in rows)}\t{throughput}\t"
          f"{', '.join(row[1] for row in rows)}")
PY
done
