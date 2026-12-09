#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands "Aila UI native resize" python3 xdotool import xvfb-run
mkdir -p target/aila-ui-work
work=$(mktemp -d "$PWD/target/aila-ui-work/native-resize.XXXXXXXX")
printf 'Aila UI native resize evidence: %s\n' "$work"
native/aila build --manifest-path examples/aila-ui-demo/aila.toml --release --target-dir "$work/build"
native/xvfb-gui.sh -a -s '-screen 0 3600x1920x24' python3 -B native/aila-ui-resize.py \
    "$work/build/release/aila-ui-demo" "$work"
