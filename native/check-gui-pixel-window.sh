#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run timeout
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path packages/gui/aila.toml

status=0
env -u DISPLAY -u WAYLAND_DISPLAY GDK_BACKEND=x11 \
    packages/gui/target/debug/gui --pixel-window-probe \
    > "$work/no-display.out" 2> "$work/no-display.err" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/no-display.out" ]
grep -Fxq 'uncaught exception: -19' "$work/no-display.err"

for mode in --pixel-window-probe --pixel-window-probe-150; do
    env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
        timeout 30s xvfb-run -a packages/gui/target/debug/gui "$mode" \
        > "$work/window.out" 2> "$work/window.err"
    [ ! -s "$work/window.err" ]
    grep -Fxq 'PIXEL WINDOW PASS' "$work/window.out"
    printf 'PASS GUI pixel window %s: GTK image, GDK readback, repeat, reopen\n' "$mode"
done
