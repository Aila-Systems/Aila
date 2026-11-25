#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=$PWD
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

events=200000
vehicles=128
python3 - "$work" "$events" "$vehicles" <<'PY'
import pathlib
import struct
import sys

destination = pathlib.Path(sys.argv[1])
events = int(sys.argv[2])
vehicles = int(sys.argv[3])
latest = [(0, 0)] * vehicles
checksum = 0
with (destination / "packets.bin").open("wb") as output:
    for index in range(events):
        vehicle = index % vehicles
        tick = index // vehicles + 1
        measured = tick - 2 if tick % 4 == 0 else tick
        position = index * 17 % 100000
        output.write(struct.pack("<BQQ", vehicle, measured, position))
        if measured > latest[vehicle][0]:
            latest[vehicle] = measured, position
        checksum += latest[vehicle][1]
(destination / "expected").write_text(f"{events} {checksum}\n")
PY

for mode in safe raw; do
    mkdir -p "$work/$mode/src"
    cat > "$work/$mode/ailang.toml" <<EOF
[package]
name = "ownership-$mode"
version = "0.1.0"
mode = "$mode"
EOF
done
printf '%s\n' 'trusted-adapters = ["std/bytes"]' >> "$work/safe/ailang.toml"

cat > "$work/safe/src/main.ail" <<'AILANG'
import { byteAt, byteLength, close, freeze, openRead, readInto } from "std/bytes";

id Vehicle;
type MeasuredAt = distinct i64;
record Position { measured: MeasuredAt, x: i64 }
record Packet { id: Vehicle, measured: MeasuredAt, x: i64 }
state Latest[Vehicle]: Position;

transition accept(packet: Packet) reads Latest[packet.id] writes Latest[packet.id].{measured, x} {
    change Latest[packet.id] as position {
        if (packet.measured > position.measured) {
            position.measured = packet.measured;
            position.x = packet.x;
        }
    }
}

function nextPacket(use input: File) -> Bytes {
    const buffer = Buffer.bytes(17);
    let length = readInto(use input, use buffer, 17);
    if (length === 0) { return Bytes(""); }
    while (length < 17) {
        const extra = readInto(use input, use buffer, 17 - length);
        if (extra === 0) { fail(); }
        length = length + extra;
    }
    return freeze(give buffer);
}

function word(packet: Bytes, start) {
    let index = start + 8;
    let result = 0;
    while (index > start) {
        index = index - 1;
        result = result * 256 + byteAt(packet, index);
    }
    return result;
}

let vehicle = 0;
while (vehicle < 128) {
    Latest.seed(Vehicle(vehicle), Position { measured: MeasuredAt(0), x: 0 });
    vehicle = vehicle + 1;
}
const input = openRead(Bytes("packets.bin"));
let events = 0;
let checksum = 0;
let bytes = nextPacket(use input);
while (byteLength(bytes) > 0) {
    const packet = Packet { id: Vehicle(byteAt(bytes, 0)), measured: MeasuredAt(word(bytes, 1)), x: word(bytes, 9) };
    accept(packet);
    const position = Latest[packet.id];
    checksum = checksum + position.x;
    events = events + 1;
    bytes = nextPacket(use input);
}
if (close(give input) !== 0) { fail(); }
AILANG

cat > "$work/raw/src/main.ail" <<'AILANG'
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

copyBytes(1000, "packets.bin\0");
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
        memory[128 + id] = x;
    }
    checksum = checksum + memory[128 + id];
    events = events + 1;
}
if (fileClose(input) !== 0) { fail(); }
AILANG

for mode in safe raw; do
    cat >> "$work/$mode/src/main.ail" <<'AILANG'

function writeNumber(value) {
    if (value >= 10) { writeNumber(value / 10); }
    write(48 + value % 10);
}

writeNumber(events);
write(" ");
writeNumber(checksum);
write("\n");
AILANG
    AILANGC="$compiler" "$project/native/ailang" build --release --manifest-path "$work/$mode/ailang.toml"
done

cd "$work"
for trial in 1 2 3; do
    order='raw safe'
    if [ "$trial" = 2 ]; then order='safe raw'; fi
    for mode in $order; do
        /usr/bin/time -f '%e %M' -o "$mode.$trial" "./$mode/target/release/ownership-$mode" > "$mode.output"
        cmp expected "$mode.output"
    done
done

printf 'Compiler SHA-256: %s\n' "$(sha256sum "$compiler" | cut -d ' ' -f 1)"
printf 'Input SHA-256: %s\n' "$(sha256sum packets.bin | cut -d ' ' -f 1)"
printf 'Input: %s packets, %s vehicles, 17 bytes per packet, 1 worker (main)\n' "$events" "$vehicles"
printf 'Verified output: %s\n' "$(cat expected)"
python3 - "$events" <<'PY'
import pathlib
import statistics
import sys

events = int(sys.argv[1])
print("Mode\tTime per run (s)\tMedian packets/s\tPeak RSS per run (KiB)\tUser-space payload copies/packet")
for mode, copies in (("raw", 1), ("safe", 2)):
    rows = [pathlib.Path(f"{mode}.{trial}").read_text().split() for trial in (1, 2, 3)]
    elapsed = statistics.median(float(row[0]) for row in rows)
    throughput = str(round(events / elapsed)) if elapsed else "below timer resolution"
    print(f"{mode}\t{', '.join(row[0] for row in rows)}\t{throughput}\t"
          f"{', '.join(row[1] for row in rows)}\t{copies}")
PY
