#!/bin/sh
set -eu
project=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
compiler=${AILANGC:-$project/target/native/ailangc}
example=$project/examples/monitor
output=${1:-target/monitor/ail-monitor}
if [ "$#" -gt 0 ]; then shift; fi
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
builder=${AILANGBUILD:-$(dirname -- "$compiler")/ailang-build}
if [ ! -x "$builder" ]; then
    "$compiler" --package --manifest-path "$project/tools/build/ailang.toml" -o "$work/ailang-build"
    builder=$work/ailang-build
fi
if [ "$#" -gt 0 ]; then
    # Construct an independent manifest for explicit baseline and candidate files.
    mkdir -p "$work/examples/monitor" "$work/examples/probe-policy" "$work/tools"
    cp -R "$example/src" "$example/ailang.toml" "$work/examples/monitor/"
    cp -R "$project/examples/probe-policy/src" "$work/examples/probe-policy/"
    for tool in probe rule-text; do
        mkdir -p "$work/tools/$tool"
        cp -R "$project/tools/$tool/ailang.toml" "$project/tools/$tool/src" "$work/tools/$tool/"
    done
    rules=$work/examples/probe-policy
    cp "$1" "$rules/policy.ail"
    inputs='["policy.ail"]'
    if [ "$#" -eq 2 ]; then
        cp "$2" "$rules/candidate.ail"
        inputs='["policy.ail", "candidate.ail"]'
    fi
    sed "s/^inputs = .*/inputs = $inputs/" "$project/examples/probe-policy/ailang.toml" > "$rules/ailang.toml"
    example=$work/examples/monitor
fi
"$builder" "$compiler" build --manifest-path "$example/ailang.toml"
mkdir -p -- "$(dirname -- "$output")"
artifact=$example/target/debug/ail-monitor
if [ ! "$artifact" -ef "$output" ]; then install -m 0755 -- "$artifact" "$output"; fi
