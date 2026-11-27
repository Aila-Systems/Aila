#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
require_example_commands child-capture python3
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
compiler=${AILANGC:-target/native/ailangc}

"$compiler" examples/child-capture/fixture.ail -o "$work/fixture"
mkdir "$work/child working directory"
touch "$work/child working directory/marker"
for profile in debug release; do
    record_example_profile "$profile" START
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path examples/child-capture/ailang.toml --target-dir "$work/build"
    python3 examples/child-capture/check.py "$work/build/$profile/child-capture" "$work/fixture" "$work/child working directory"
    record_example_profile "$profile" PASS
done

mkdir -p "$work/ungranted/src"
cat > "$work/ungranted/ailang.toml" <<'AILANG'
[package]
name = "ungranted-command"
version = "0.1.0"
mode = "safe"
AILANG
printf '%s\n' 'import { capture } from "std/command";' > "$work/ungranted/src/main.ail"
status=0
native/ailang build --manifest-path "$work/ungranted/ailang.toml" --target-dir "$work/ungranted/build" 2> "$work/error" || status=$?
[ "$status" = 2 ]
grep -Fq 'SAFE003 adapter must be named in [package].trusted-adapters' "$work/error"
grep -Fq 'std/command' "$work/error"
printf '%s\n' 'PASS child-capture: raw child ELF, fair dual-stream capture, argv/env/cwd, distinct launch errors, both timeout paths, and descriptor cleanup'
