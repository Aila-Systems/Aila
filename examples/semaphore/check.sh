#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

printf '%s\n' 'first worker released the permit' 'second worker acquired the permit' > "$work/expected"
for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path examples/semaphore/ailang.toml --target-dir "$work/build"
    timeout 12 "$work/build/$profile/semaphore" > "$work/actual"
    cmp "$work/expected" "$work/actual"
    native/ailang test ${flag:+"$flag"} --manifest-path stdlib/ailang.toml --filter semaphore --target-dir "$work/tests"
done
printf '%s\n' 'PASS semaphore: two-worker handoff, cancellation, deadline, shutdown and scoped release'
