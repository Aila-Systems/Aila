#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run xdotool timeout python3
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

env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
    timeout 20s xvfb-run -a sh -c '
    set -eu
    packages/gui/target/debug/gui --pixel-window-input > "$1/input.out" 2> "$1/input.err" &
    process=$!
    trap '\''kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'\'' EXIT
    window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila pixel input$")
    sleep 1
    python3 native/check-gui-clipboard.py "Буфер Aila"
    xdotool windowfocus "$window" mousemove --window "$window" 150 90 click 1
    xdotool windowfocus "$window" type --clearmodifiers --delay 30 "Привет"
    xdotool windowfocus "$window" key Escape
    wait "$process"
    trap - EXIT
' sh "$work"
[ ! -s "$work/input.err" ]
grep -Fxq 'PIXEL INPUT PASS' "$work/input.out"
printf 'PASS GUI pixel window events: scaled pointer, Cyrillic commit, external clipboard, Escape\n'

env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
    timeout 20s xvfb-run -a sh -c '
    set -eu
    packages/gui/target/debug/gui --pixel-window-drag-probe > "$1/drag.out" 2> "$1/drag.err" &
    process=$!
    trap '\''kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'\'' EXIT
    window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila pixel drag$")
    xdotool windowfocus "$window" mousemove --window "$window" 40 20 click 1
    xdotool windowfocus "$window" mousemove --window "$window" 220 80 click 1
    xdotool windowfocus "$window" key Escape
    wait "$process"
    trap - EXIT
' sh "$work"
[ ! -s "$work/drag.err" ]
printf 'MOVE REQUESTED\nRESIZE REQUESTED\n' > "$work/drag.expected"
cmp -s "$work/drag.expected" "$work/drag.out"
printf 'PASS GUI pixel window drag requests: one native action per click\n'

env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
    timeout 20s xvfb-run -a packages/gui/target/debug/gui --pixel-window-close \
    > "$work/close.out" 2> "$work/close.err"
[ ! -s "$work/close.err" ]
grep -Fxq 'PIXEL INPUT PASS' "$work/close.out"
printf 'PASS GUI pixel window close request: GTK action, Aila event\n'
