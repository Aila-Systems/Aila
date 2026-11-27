#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
require_live=0
case $#:${1:-} in
    0:) ;;
    1:--require-live) require_live=1 ;;
    *) printf '%s\n' 'usage: sh native/check-examples.sh [--require-live]' >&2; exit 2 ;;
esac
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

run_live() {
    status=0
    sh "examples/$1/check.sh" || status=$?
    if [ "$status" -eq 77 ] && [ "$require_live" -eq 0 ]; then return 0; fi
    return "$status"
}

native/ailang run examples/script/hello.ail > "$work/hello"
printf 'Привет, AILang!\n' > "$work/expected"
cmp "$work/hello" "$work/expected"
printf 'AILang\000\377\n' > "$work/input"
native/ailang run examples/script/echo.ail --input "$work/input" > "$work/echo"
cmp "$work/input" "$work/echo"
native/ailang core run examples/core/echo.ail "$work/input" > "$work/core"
cmp "$work/input" "$work/core"
if [ -n "${AILANG_STDLIB_REPORT:-}" ]; then
    sh native/check-stdlib-references.sh "$AILANG_STDLIB_REPORT"
else
    sh examples/log-frequency/check.sh
    sh examples/calendar-reminders/check.sh
    sh examples/child-capture/check.sh
    sh examples/tree-search/check.sh
    sh examples/csv-json/check.sh
    sh examples/invoice-reconcile/check.sh
    sh examples/job-queue/check.sh
    sh examples/observable-map/check.sh
    run_live https-download
    run_live sqlite-http
fi

native/ailang test --manifest-path examples/packet/ailang.toml --target-dir "$work/packet"
native/ailang run examples/packet/position.ail examples/packet/late-packet.trace > "$work/replay"
grep -Fxq 'program: position_stays_fresh PASSED ON TRACE (1 checked)' "$work/replay"
status=0
native/ailang compare examples/packet/position.ail examples/packet/position-regression.ail \
    examples/packet/late-packet.trace > "$work/compare" || status=$?
[ "$status" -eq 1 ]
grep -Fxq 'First behavioral difference at event 2: 11:55 12:02 P2' "$work/compare"
grep -Fxq 'candidate: position_stays_fresh VIOLATED at event 2 (after.measured_at >= before.measured_at)' "$work/compare"
native/ailang test --manifest-path examples/probe-policy/ailang.toml --target-dir "$work/probe"
sh native/check-state.sh "${AILANGC:-target/native/ailangc}"
sh native/check-maybe.sh "${AILANGC:-target/native/ailangc}"
sh native/check-doc-examples.sh "${AILANGC:-target/native/ailangc}"

run_live http
run_live monitor
run_live ed25519
run_live gzip-stream
run_live localization
run_live network-addresses
run_live zip-flat
sh examples/event-log/check.sh
sh examples/kv-store/check.sh
sh examples/schema-evolution/check.sh
sh examples/telemetry-normalizer/check.sh
sh examples/semaphore/check.sh
sh stdlib/tests/fixtures/config-live.sh
run_live tunnel
run_live gtk
printf '%s\n' 'AILang example checks finished.'
