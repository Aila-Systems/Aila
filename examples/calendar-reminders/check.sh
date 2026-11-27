#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
zone=$PWD/stdlib/tests/fixtures/tzif/warsaw-2026b.tzif
printf '%s  %s\n' 4e22c33db79517472480b54491a49e0da299f3072d7490ce97f1c4fd6779acab "$zone" | sha256sum -c
printf '%s\n' '2026-03-28T08:00:00Z' '2026-03-29T07:00:00Z' '2026-03-30T07:00:00Z' > "$work/expected"

for profile in debug release; do
    record_example_profile "$profile" START
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path examples/calendar-reminders/ailang.toml --target-dir "$work/build"
    program=$work/build/$profile/calendar-reminders
    TZ=UTC "$program" "$zone" > "$work/actual"
    cmp "$work/expected" "$work/actual"
    TZ=Pacific/Honolulu "$program" "$zone" > "$work/actual"
    cmp "$work/expected" "$work/actual"
    status=0
    "$program" "$zone" --gap > "$work/actual" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/actual" ]
    grep -Fxq 'local time is absent' "$work/error"
    record_example_profile "$profile" PASS
done
printf '%s\n' 'PASS calendar-reminders: pinned TZif, independent clocks and rejected spring gap'
