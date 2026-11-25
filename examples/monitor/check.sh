#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
policy=examples/monitor/policy.ail
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
project=$PWD
compiler=${AILANGC:-$project/target/native/ailangc}
builder=${AILANGBUILD:-$(dirname -- "$compiler")/ailang-build}
if [ ! -x "$builder" ]; then
    "$compiler" --package --manifest-path tools/build/ailang.toml -o "$work/ailang-build"
    builder=$work/ailang-build
fi
AILANGC="$compiler" AILANGBUILD="$builder" unshare --user --map-root-user --net sh -c '
    set -eu
    ip link set lo up
    exec "$@"
' sh "$project/native/ailang" test --manifest-path "$project/examples/monitor/ailang.toml" \
    > "$work/native-test.out" 2> "$work/native-test.err"
grep -Fxq 'PASS live.ail' "$work/native-test.err"
grep -Fxq 'Compared 7 probes; 2 differences' "$work/native-test.out"
sh examples/monitor/build.sh "$work/ail-monitor"
readelf -lW "$work/ail-monitor" > "$work/headers"
if grep -q INTERP "$work/headers"; then exit 1; fi
unshare --user --map-root-user --net python3 -B tests/native/monitor.py "$work"

sed 's/probe.failures >= 3/probe.failures >= 2/' "$policy" > "$work/earlier.ail"
sh examples/monitor/build.sh "$work/comparison" "$policy" "$work/earlier.ail"
"$work/comparison" compare "$work/probes.trace" > "$work/report"
grep -Fxq 'event 2: baseline Up None; candidate Down IncidentOpened (open_incident)' "$work/report"
grep -Fxq 'event 3: baseline Down IncidentOpened (open_incident); candidate Down None' "$work/report"
grep -Fxq 'Compared 7 probes; 2 differences' "$work/report"

# Candidate weakens its own assertion as well as the opening rule.
# The baseline property must still reject its repeated notification.
sed -e '0,/given before.status == Up/s//given probe.result == Failed/' \
    -e '/property no_duplicate_open/,/^$/s/require before.status == Up/require after.status == Down/' \
    "$policy" > "$work/duplicate.ail"
sh examples/monitor/build.sh "$work/duplicate" "$policy" "$work/duplicate.ail"
status=0
"$work/duplicate" compare "$work/probes.trace" > "$work/report" 2> "$work/error" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/report" ]
grep -Fxq 'Property no_duplicate_open violated by open_incident on candidate at event 4 (fail, before Down, after Down, IncidentOpened)' "$work/error"

# Catch the failed transition and inspect the same profile buffer afterwards.
rollback=$work/rollback/examples/probe-policy
mkdir -p "$rollback/tests"
cp -R examples/probe-policy/ailang.toml examples/probe-policy/src "$rollback/"
cp "$policy" "$rollback/policy.ail"
cp "$work/duplicate.ail" "$rollback/policy-earlier.ail"
for tool in probe rule-text; do
    mkdir -p "$work/rollback/tools/$tool"
    cp -R "tools/$tool/ailang.toml" "tools/$tool/src" "$work/rollback/tools/$tool/"
done
cat > "$rollback/tests/rollback.ail" <<'AILANG'
import { bufferBytes, bufferLength } from "std/bytes";
import { monitorAdvance, monitorIncident, monitorInitialize, monitorIsUp } from "../src/lib.ail";

const state = monitorInitialize();
monitorAdvance(use state, 1, 1, false);
monitorAdvance(use state, 1, 2, false);
const opened = monitorAdvance(use state, 1, 3, false);
if (monitorIncident(opened) !== 1 || monitorIsUp(use state)) { fail(); }
const committed = bufferBytes(use state, 0, bufferLength(use state));
let rejected = false;
try { monitorAdvance(use state, 1, 4, false); }
catch (error) {
    if (error !== -1001) { throw error; }
    rejected = true;
}
if (!rejected || bufferBytes(use state, 0, bufferLength(use state)) !== committed) { fail(); }
AILANG
AILANGC="$compiler" AILANGBUILD="$builder" native/ailang test --manifest-path "$rollback/ailang.toml" \
    > "$work/rollback.out" 2> "$work/rollback.err"
grep -Fxq 'PASS rollback.ail' "$work/rollback.err"
grep -Fxq 'Property no_duplicate_open violated by open_incident on candidate at event 4 (fail, before Down, after Down, IncidentOpened)' "$work/rollback.err"

cat "$policy" > "$work/ambiguous.ail"
cat >> "$work/ambiguous.ail" <<'AILANG'

rule also_open on Probe
  given probe.failures >= 3
  replace status with Down
  emit IncidentOpened
AILANG
sh examples/monitor/build.sh "$work/ambiguous" "$work/ambiguous.ail"
status=0
"$work/ambiguous" replay "$work/probes.trace" > "$work/report" 2> "$work/error" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/report" ]
grep -Fq 'AmbiguousRule open_incident and also_open on baseline at event 3' "$work/error"

sed 's/probe.failures >= 3/probe.failures >= Down/' "$policy" > "$work/malformed.ail"
status=0
sh examples/monitor/build.sh "$work/malformed" "$work/malformed.ail" 2> "$work/error" || status=$?
[ "$status" = 2 ]
[ ! -e "$work/malformed" ]
grep -Fq 'policy.ail:3: invalid comparison value' "$work/error"

printf '%s\n' 'Probe comparison, baseline properties and conflicting rules verified.'
