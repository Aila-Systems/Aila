#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
out=$(realpath -m "${1:?usage: sh native/capture-oop-baseline.sh OUTPUT_DIRECTORY}")
mkdir -p "$out"
AILAC=$(realpath "${AILAC:-target/native/ailac}")
export AILAC
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

run() { sh native/aila run "$@"; }

run examples/maybe/emit-trace.aila > "$work/maybe.ailtr"
run examples/maybe/replay.aila "$work/maybe.ailtr" --explain > "$out/maybe.stdout" 2> "$out/maybe.explain"
sh native/aila compare examples/maybe/replay.aila examples/maybe/replay.aila \
    "$work/maybe.ailtr" > "$out/maybe.properties"
"$AILAC" --contracts --manifest-path examples/maybe/aila.toml > "$out/maybe.contracts"
"$AILAC" --state-reads --manifest-path examples/maybe/aila.toml > "$work/maybe.reads"

source=examples/state-transport/src/main.aila
run --manifest-path examples/state-transport/aila.toml --target-dir "$work/build" \
    -- --emit > "$work/transport.ailtr"
run "$source" "$work/transport.ailtr" --explain > "$out/transport.stdout" 2> "$out/transport.explain"
run examples/state-transport.aila "$work/transport.ailtr" > "$out/transport.alias"
cmp "$out/transport.stdout" "$out/transport.alias"
sh native/aila compare "$source" "$source" "$work/transport.ailtr" > "$out/transport.properties"
(cd "$work" && sha256sum maybe.ailtr transport.ailtr) > "$out/traces.sha256"

run examples/packet/position.aila examples/packet/late-packet.trace > "$out/packet.stdout"
status=0
sh native/aila compare examples/packet/position.aila examples/packet/position-regression.aila \
    examples/packet/late-packet.trace > "$out/packet.properties" || status=$?
[ "$status" = 1 ]
printf '%s\n' "$status" > "$out/packet.status"

printf '%s\n' ok fail fail fail ok ok ok > "$work/probe.trace"
sh native/aila build --manifest-path examples/monitor/aila.toml --target-dir "$work/monitor"
"$work/monitor/debug/ail-monitor" replay "$work/probe.trace" > "$out/probe.stdout"
"$work/monitor/debug/ail-monitor" compare "$work/probe.trace" > "$out/probe.properties"

printf '%s\n' 'const value = 1;' 'value = 2;' > "$work/invalid.aila"
status=0
(cd "$work" && "$AILAC" invalid.aila -o invalid) > "$out/invalid.stdout" 2> "$out/invalid.stderr" || status=$?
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
