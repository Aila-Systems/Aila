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

mkdir -p "$work/timer/src"
cat > "$work/timer/aila.toml" <<TOML
[package]
name = "pixel-timer"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes", "std/bytes"]
[dependencies]
gui = { path = "$PWD/packages/gui" }
TOML
cat > "$work/timer/src/main.aila" <<'AILA'
import { GuiEventKind, PixelWindow } from "gui";

function expectTimer(use window: PixelWindow, id: i64) {
    let waiting = true;
    while (waiting) {
        const event = (use window).next();
        if (event.kind() === GuiEventKind.TimerFired) {
            if (event.detail() !== id || event.windowId() !== window.id()) { fail(); }
            waiting = false;
        }
    }
}

function expectInactiveTimer(use window: PixelWindow, id: i64) {
    let missing = false;
    try { (use window).cancelTimer(id); }
    catch (reason) { if (reason !== -2) { throw reason; } missing = true; }
    if (!missing) { fail(); }
}

const window = new PixelWindow();
(use window).open(64, 48, Bytes("Aila timer probe"));
const cancelled = (use window).startTimer(15);
(use window).cancelTimer(cancelled);
expectInactiveTimer(use window, cancelled);
const first = (use window).startTimer(60);
expectTimer(use window, first);
expectInactiveTimer(use window, first);
const pendingAtClose = (use window).startTimer(15);
const firstWindow = window.id();
(use window).close();
(use window).open(64, 48, Bytes("Aila timer reopened"));
if (window.id() === firstWindow) { fail(); }
expectInactiveTimer(use window, pendingAtClose);
const last = (use window).startTimer(60);
if (last <= pendingAtClose) { fail(); }
expectTimer(use window, last);
(use window).close();
write("PIXEL TIMER PASS\n");
AILA
native/aila build --manifest-path "$work/timer/aila.toml"
env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
    timeout 20s xvfb-run -a "$work/timer/target/debug/pixel-timer" \
    > "$work/timer.out" 2> "$work/timer.err"
[ ! -s "$work/timer.err" ]
grep -Fxq 'PIXEL TIMER PASS' "$work/timer.out"
printf 'PASS GUI pixel window timers: one shot, cancel, close and reopen\n'
