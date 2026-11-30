#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cp tests/native/object-state.aila "$work/forecast.aila"

"$compiler" --safe "$work/forecast.aila" -o "$work/forecast"
[ "$("$work/forecast" 2>"$work/property")" = 'state contracts through virtual calls ok' ]
grep -Fq 'StateProperty: positive' "$work/property"
"$compiler" --safe --state-reads "$work/forecast.aila" > "$work/reads"
grep -Fq '"rule":"forecast","unit":"","state":"Signals","state_unit":"","key":"$1"' "$work/reads"

reject() {
    status=0
    "$compiler" --safe --check "$work/candidate.aila" > "$work/out" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/out" ]
    if ! grep -Fq "$1" "$work/error"; then cat "$work/error" >&2; return 1; fi
}

sed '/^transition forecast/ { n; s/reads Signals\[key\]//; }' "$work/forecast.aila" > "$work/candidate.aila"
reject 'STATE014 helper rights are outside the caller contract'

sed -e '/^state Signals/a state Extra[Vehicle]: Signal;' \
    -e '/public override method present/{n; s/reads Signals\[key\]/reads Signals[key], Extra[key]/;}' \
    "$work/forecast.aila" > "$work/candidate.aila"
reject 'OOP035 implementation expands its state contract'

printf '%s\n' 'Object dispatch preserves state permissions, observed keys and rollback.'

cat > "$work/candidate.aila" <<'AIL'
record Signal { strength: i64 }
state Signals[i64]: Signal;
function writeHidden(key) { Signals.seed(key, Signal { strength: 1 }); }
function bridge(key) { writeHidden(key); }
protocol Decoder { method decode(view self, key: i64); }
class DecoderImpl {
    public method decode(view self, key: i64) { bridge(key); }
}
impl Decoder for DecoderImpl;
AIL
reject 'OOP037 method reaches I/O or an external effect without io'
grep -Fq "calls 'bridge'" "$work/error"
grep -Fq "calls 'writeHidden'" "$work/error"
grep -Fq "external effect 'Signals'" "$work/error"
status=0
"$compiler" --safe --check "$work/candidate.aila" --diagnostics=json 2>"$work/json" || status=$?
[ "$status" = 2 ]
python3 - "$work/json" <<'PY'
import json
from pathlib import Path
import sys

diagnostic = json.loads(Path(sys.argv[1]).read_text())
assert diagnostic["code"] == "OOP037", diagnostic
messages = {row["message"] for row in diagnostic["related"]}
assert {"external effect 'Signals'", "calls 'bridge'", "calls 'writeHidden'"} <= messages, diagnostic
PY

sed 's/public method decode(view self, key: i64)/public method decode(view self, key: i64) io/' \
    "$work/candidate.aila" > "$work/io-expansion.aila"
mv "$work/io-expansion.aila" "$work/candidate.aila"
reject 'OOP036 implementation expands its I/O contract'
sed 's/method decode(view self, key: i64);/method decode(view self, key: i64) io;/' \
    "$work/candidate.aila" > "$work/explicit.aila"
cat >> "$work/explicit.aila" <<'AIL'
transition verifyUnsafe() {
    const decoder: Decoder = new DecoderImpl();
    decoder.decode(1);
}
AIL
cp "$work/explicit.aila" "$work/candidate.aila"
reject 'STATE011 transition reaches an external effect'
sed '/^transition verifyUnsafe/,$d' "$work/explicit.aila" > "$work/explicit-run.aila"
cat >> "$work/explicit-run.aila" <<'AIL'
const decoder: Decoder = new DecoderImpl();
decoder.decode(1);
if (!Signals.has(1)) { fail(); }
AIL
"$compiler" --safe "$work/explicit-run.aila" -o "$work/explicit-run"
"$work/explicit-run"

printf '%s\n' 'State effects, pure protocols and transitive I/O diagnostics verified.'

cat > "$work/schema.aila" <<'AIL'
record Pulse schema "object.state.pulse" version 1 { vehicle @1: Vehicle, strength @2: i64 }
AIL
printf '%s\n' 'id Vehicle;' > "$work/input.aila"
cat "$work/schema.aila" >> "$work/input.aila"
cat >> "$work/input.aila" <<'AIL'
trace.write(Pulse { vehicle: Vehicle(1), strength: 20 });
trace.write(Pulse { vehicle: Vehicle(1), strength: 5 });
AIL
"$compiler" --safe "$work/input.aila" -o "$work/emit"
"$work/emit" > "$work/pulses.ailtr"
sed '/^const key = Vehicle(1);/,$d' "$work/forecast.aila" > "$work/baseline.aila"
cat "$work/schema.aila" >> "$work/baseline.aila"
cat >> "$work/baseline.aila" <<'AIL'
while (trace.more()) {
    const pulse = trace.read(Pulse);
    publish(pulse.vehicle, pulse.strength);
}
AIL
sed '/return super.reportedStrength(strength);/i\        if (strength === 5) { return -5; }' \
    "$work/baseline.aila" > "$work/candidate.aila"
status=0
AILAC="$compiler" sh native/aila compare "$work/baseline.aila" "$work/candidate.aila" "$work/pulses.ailtr" \
    > "$work/difference" 2> "$work/property" || status=$?
[ "$status" = 2 ]
grep -Fq 'First transition difference at event 2.' "$work/difference"
grep -Fq 'Baseline property violation on the candidate draft.' "$work/property"
grep -Fq 'StateProperty: positive' "$work/property"
printf '%s\n' 'Replay locates a property violation in an overridden method at event 2.'
