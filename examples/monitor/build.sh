#!/bin/sh
set -eu
project=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
compiler=${AILANGC:-$project/target/native/ailangc}
example=$project/examples/monitor
output=${1:-target/monitor/ail-monitor}
if [ "$#" -gt 0 ]; then shift; fi
if [ "$#" -eq 0 ]; then set -- "$example/policy.ail"; fi
if [ "$#" -gt 2 ]; then
    printf '%s\n' 'usage: build.sh [output [baseline [candidate]]]' >&2
    exit 2
fi
for policy do
    if [ "$policy" -ef "$output" ]; then
        printf '%s\n' 'Choose an output separate from the policy files.' >&2
        exit 2
    fi
done
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cat "$project/bootstrap/lexer.ail" "$project/native/packet-text.ail" "$example/model.ail" \
    "$example/policy-compile.ail" > "$work/compiler.ail"
"$compiler" "$work/compiler.ail" -o "$work/policy-compile"
"$work/policy-compile" "$@" > "$work/policy.ail"
cat "$project/native/files.ail" "$project/native/sockets.ail" "$project/bootstrap/lexer.ail" \
    "$project/native/packet-text.ail" "$example/model.ail" "$work/policy.ail" \
    "$example/state.ail" "$example/monitor.ail" > "$work/monitor.ail"
mkdir -p -- "$(dirname -- "$output")"
"$compiler" "$work/monitor.ail" -o "$output"
