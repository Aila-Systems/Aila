#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
require_example_commands csv-json python3
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

for profile in debug release; do
    record_example_profile "$profile" START
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path examples/csv-json/ailang.toml --target-dir "$work"
    python3 examples/csv-json/check.py "$work/$profile/csv-json"
    record_example_profile "$profile" PASS
done
