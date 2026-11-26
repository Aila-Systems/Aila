#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cp tests/native/object-state.ail "$work/forecast.ail"

"$compiler" --safe "$work/forecast.ail" -o "$work/forecast"
[ "$("$work/forecast" 2>"$work/property")" = 'state contracts through virtual calls ok' ]
grep -Fq 'StateProperty: positive' "$work/property"
"$compiler" --safe --state-reads "$work/forecast.ail" > "$work/reads"
grep -Fq '"rule":"forecast","unit":"","state":"Signals","state_unit":"","key":"$1"' "$work/reads"

reject() {
    status=0
    "$compiler" --safe --check "$work/candidate.ail" > "$work/out" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/out" ]
    if ! grep -Fq "$1" "$work/error"; then cat "$work/error" >&2; return 1; fi
}

sed '/^transition forecast/ { n; s/reads Signals\[key\]//; }' "$work/forecast.ail" > "$work/candidate.ail"
reject 'STATE014 helper rights are outside the caller contract'

sed -e '/^state Signals/a state Extra[Vehicle]: Signal;' \
    -e '/public override method present/{n; s/reads Signals\[key\]/reads Signals[key], Extra[key]/;}' \
    "$work/forecast.ail" > "$work/candidate.ail"
reject 'OOP035 implementation expands its state contract'

printf '%s\n' 'Object dispatch preserves state permissions, observed keys and rollback.'

cat > "$work/candidate.ail" <<'AIL'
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
"$compiler" --safe --check "$work/candidate.ail" --diagnostics=json 2>"$work/json" || status=$?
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
    "$work/candidate.ail" > "$work/io-expansion.ail"
mv "$work/io-expansion.ail" "$work/candidate.ail"
reject 'OOP036 implementation expands its I/O contract'
sed 's/method decode(view self, key: i64);/method decode(view self, key: i64) io;/' \
    "$work/candidate.ail" > "$work/explicit.ail"
cat >> "$work/explicit.ail" <<'AIL'
transition verifyUnsafe() {
    const decoder: Decoder = new DecoderImpl();
    decoder.decode(1);
}
AIL
cp "$work/explicit.ail" "$work/candidate.ail"
reject 'STATE011 transition reaches an external effect'
sed '/^transition verifyUnsafe/,$d' "$work/explicit.ail" > "$work/explicit-run.ail"
cat >> "$work/explicit-run.ail" <<'AIL'
const decoder: Decoder = new DecoderImpl();
decoder.decode(1);
if (!Signals.has(1)) { fail(); }
AIL
"$compiler" --safe "$work/explicit-run.ail" -o "$work/explicit-run"
"$work/explicit-run"

printf '%s\n' 'State effects, pure protocols and transitive I/O diagnostics verified.'

cat > "$work/schema.ail" <<'AIL'
record Pulse schema "object.state.pulse" version 1 { vehicle @1: Vehicle, strength @2: i64 }
AIL
printf '%s\n' 'id Vehicle;' > "$work/input.ail"
cat "$work/schema.ail" >> "$work/input.ail"
cat >> "$work/input.ail" <<'AIL'
trace.write(Pulse { vehicle: Vehicle(1), strength: 20 });
trace.write(Pulse { vehicle: Vehicle(1), strength: 5 });
AIL
"$compiler" --safe "$work/input.ail" -o "$work/emit"
"$work/emit" > "$work/pulses.ailtr"
sed '/^const key = Vehicle(1);/,$d' "$work/forecast.ail" > "$work/baseline.ail"
cat "$work/schema.ail" >> "$work/baseline.ail"
cat >> "$work/baseline.ail" <<'AIL'
while (trace.more()) {
    const pulse = trace.read(Pulse);
    publish(pulse.vehicle, pulse.strength);
}
AIL
sed '/return super.reportedStrength(strength);/i\        if (strength === 5) { return -5; }' \
    "$work/baseline.ail" > "$work/candidate.ail"
status=0
AILANGC="$compiler" sh native/ailang compare "$work/baseline.ail" "$work/candidate.ail" "$work/pulses.ailtr" \
    > "$work/difference" 2> "$work/property" || status=$?
[ "$status" = 2 ]
grep -Fq 'First transition difference at event 2.' "$work/difference"
grep -Fq 'Baseline property violation on the candidate draft.' "$work/property"
grep -Fq 'StateProperty: positive' "$work/property"
printf '%s\n' 'Replay locates a property violation in an overridden method at event 2.'
