#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands "Aila UI native MDI" xdotool import timeout xvfb-run dbus-run-session python3
python3 -B -c 'from PIL import Image' 2>/dev/null || skip_example_check 'Aila UI native MDI' 'missing Pillow'

mkdir -p target/aila-ui-work
work=$(mktemp -d "$PWD/target/aila-ui-work/native-mdi.XXXXXXXX")
printf 'Aila UI native MDI evidence: %s\n' "$work"
native/aila build --manifest-path examples/aila-ui-demo/aila.toml --release --target-dir "$work/build"
for scale in 100 150; do
    mkdir "$work/$scale"
    GDK_BACKEND=x11 GDK_SCALE=1 LC_ALL=C.UTF-8 timeout 125s native/xvfb-gui.sh -a \
        -s '-screen 0 2200x1500x24' python3 -B native/check-aila-ui-mdi.py \
        "$work/build/release/aila-ui-demo" "$work/$scale" "$scale"
done
