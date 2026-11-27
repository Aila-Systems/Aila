#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

printf '%s\n' 'A completed' 'B completed' > "$work/expected"
for profile in debug release; do
    record_example_profile "$profile" START
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path examples/job-queue/ailang.toml --target-dir "$work/build"
    timeout 12 "$work/build/$profile/job-queue" > "$work/actual"
    cmp "$work/expected" "$work/actual"
    native/ailang test ${flag:+"$flag"} --manifest-path stdlib/ailang.toml --filter job-queue --target-dir "$work/tests"
    record_example_profile "$profile" PASS
done
printf '%s\n' 'PASS job-queue: FIFO backpressure, cancellation, deadline and close return the correct owner'
