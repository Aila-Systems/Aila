#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands "Aila UI native theme switching" python3 xdotool xset import timeout xvfb-run dbus-run-session
python3 -B -c 'from PIL import Image'

mkdir -p target/aila-ui-work
work=$(mktemp -d "$PWD/target/aila-ui-work/native-themes.XXXXXXXX")
printf 'Aila UI native theme evidence: %s\n' "$work"
native/aila build --manifest-path examples/aila-ui-demo/aila.toml --release --target-dir "$work/build"
if [ -n "${AILA_UI_X_DISPLAY:-}" ]; then
    set -- -n "$AILA_UI_X_DISPLAY"
else
    set -- -a
fi
for scale in 100 150; do
    for phase in main modal; do
        timeout 240s native/xvfb-gui.sh "$@" -s '-screen 0 2200x1500x24' \
            python3 -B native/check-aila-ui-themes.py "$work/build/release/aila-ui-demo" \
            "$work/$scale-$phase" "$scale" "$phase"
    done
done
