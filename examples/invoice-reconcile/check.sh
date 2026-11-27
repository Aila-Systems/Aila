#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

printf '%s\n' invoice,amount A,1.005 A,2.005 B,-2.355 > "$work/input"
printf '%s\n' invoice,amount B,-2.355 A,2.005 A,1.005 > "$work/reordered"
printf '%s\n' 'A = 3.00' 'B = -2.36' 'total = 0.64' > "$work/expected"
cp "$work/input" "$work/bad"
printf '%s\n' B,2x >> "$work/bad"
for profile in debug release; do
    record_example_profile "$profile" START
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path examples/invoice-reconcile/ailang.toml --target-dir "$work/build"
    program=$work/build/$profile/invoice-reconcile
    "$program" < "$work/input" > "$work/actual"
    cmp "$work/expected" "$work/actual"
    "$program" < "$work/reordered" > "$work/actual"
    cmp "$work/expected" "$work/actual"
    status=0
    "$program" < "$work/bad" > "$work/actual" 2> "$work/error" || status=$?
    [ "$status" -eq 2 ]
    [ ! -s "$work/actual" ]
    grep -Fxq 'invalid amount at data record 4' "$work/error"
    record_example_profile "$profile" PASS
done
printf '%s\n' 'PASS invoice-reconcile: exact half-even totals, permuted rows, malformed amount without publication'
