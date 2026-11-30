#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

printf '%s\n' 'first worker released the permit' 'second worker acquired the permit' > "$work/expected"
for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/aila build ${flag:+"$flag"} --manifest-path examples/semaphore/aila.toml --target-dir "$work/build"
    timeout 12 "$work/build/$profile/semaphore" > "$work/actual"
    cmp "$work/expected" "$work/actual"
    native/aila test ${flag:+"$flag"} --manifest-path stdlib/aila.toml --filter semaphore --target-dir "$work/tests"
done
printf '%s\n' 'PASS semaphore: two-worker handoff, cancellation, deadline, shutdown and scoped release'
