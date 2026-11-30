#!/bin/sh
set -eu
project=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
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
if [ "$#" -gt 0 ]; then
    # Construct an independent manifest for explicit baseline and candidate files.
    mkdir -p "$work/examples/monitor" "$work/examples/probe-policy" "$work/tools"
    cp -R "$example/src" "$example/aila.toml" "$work/examples/monitor/"
    cp -R "$project/examples/probe-policy/src" "$work/examples/probe-policy/"
    for tool in probe rule-text; do
        mkdir -p "$work/tools/$tool"
        cp -R "$project/tools/$tool/aila.toml" "$project/tools/$tool/src" "$work/tools/$tool/"
    done
    rules=$work/examples/probe-policy
    cp "$1" "$rules/policy.aila"
    inputs='["policy.aila"]'
    if [ "$#" -eq 2 ]; then
        cp "$2" "$rules/candidate.aila"
        inputs='["policy.aila", "candidate.aila"]'
    fi
    sed "s/^inputs = .*/inputs = $inputs/" "$project/examples/probe-policy/aila.toml" > "$rules/aila.toml"
    example=$work/examples/monitor
fi
"$project/native/aila" build --manifest-path "$example/aila.toml"
mkdir -p -- "$(dirname -- "$output")"
artifact=$example/target/debug/ail-monitor
if [ ! "$artifact" -ef "$output" ]; then install -m 0755 -- "$artifact" "$output"; fi
