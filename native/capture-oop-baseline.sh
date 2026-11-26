#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
out=$(realpath -m "${1:?usage: sh native/capture-oop-baseline.sh OUTPUT_DIRECTORY}")
mkdir -p "$out"
AILANGC=$(realpath "${AILANGC:-target/native/ailangc}")
export AILANGC
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

run() { sh native/ailang run "$@"; }

run examples/maybe/emit-trace.ail > "$work/maybe.ailtr"
run examples/maybe/replay.ail "$work/maybe.ailtr" --explain > "$out/maybe.stdout" 2> "$out/maybe.explain"
sh native/ailang compare examples/maybe/replay.ail examples/maybe/replay.ail \
    "$work/maybe.ailtr" > "$out/maybe.properties"
"$AILANGC" --contracts --manifest-path examples/maybe/ailang.toml > "$out/maybe.contracts"
"$AILANGC" --state-reads --manifest-path examples/maybe/ailang.toml > "$work/maybe.reads"

source=examples/state-transport/src/main.ail
run --manifest-path examples/state-transport/ailang.toml --target-dir "$work/build" \
    -- --emit > "$work/transport.ailtr"
run "$source" "$work/transport.ailtr" --explain > "$out/transport.stdout" 2> "$out/transport.explain"
run examples/state-transport.ail "$work/transport.ailtr" > "$out/transport.alias"
cmp "$out/transport.stdout" "$out/transport.alias"
sh native/ailang compare "$source" "$source" "$work/transport.ailtr" > "$out/transport.properties"
(cd "$work" && sha256sum maybe.ailtr transport.ailtr) > "$out/traces.sha256"

run examples/packet/position.ail examples/packet/late-packet.trace > "$out/packet.stdout"
status=0
sh native/ailang compare examples/packet/position.ail examples/packet/position-regression.ail \
    examples/packet/late-packet.trace > "$out/packet.properties" || status=$?
[ "$status" = 1 ]
printf '%s\n' "$status" > "$out/packet.status"

printf '%s\n' ok fail fail fail ok ok ok > "$work/probe.trace"
sh native/ailang build --manifest-path examples/monitor/ailang.toml --target-dir "$work/monitor"
"$work/monitor/debug/ail-monitor" replay "$work/probe.trace" > "$out/probe.stdout"
"$work/monitor/debug/ail-monitor" compare "$work/probe.trace" > "$out/probe.properties"

printf '%s\n' 'const value = 1;' 'value = 2;' > "$work/invalid.ail"
status=0
(cd "$work" && "$AILANGC" invalid.ail -o invalid) > "$out/invalid.stdout" 2> "$out/invalid.stderr" || status=$?
[ "$status" = 2 ]
[ ! -e "$work/invalid" ]
printf '%s\n' "$status" > "$out/invalid.status"

python3 - "$work/maybe.reads" "$out/maybe.reads" "$PWD/" <<'PY'
from pathlib import Path
import re
import sys

source, output, prefix = sys.argv[1:]
report = Path(source).read_text().replace(prefix, "")
Path(output).write_text(re.sub(r"target/native/\.stdlib-[0-9a-f]{64}/", "stdlib/", report))
PY
