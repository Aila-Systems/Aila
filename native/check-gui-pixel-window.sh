#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI cc xvfb-run dbus-run-session xdotool xmodmap timeout python3
mkdir -p target
work=$(mktemp -d "$PWD/target/check-gui-pixel-window.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
cc -std=c11 -Wall -Wextra -Werror native/fixtures/gui-window-queue.c -o "$work/window-queue"
"$work/window-queue"
cc -std=c11 -Wall -Wextra -Werror native/fixtures/gui-pointer-crossing.c -o "$work/pointer-crossing" -ldl -pthread -lm
"$work/pointer-crossing"
native/aila build --manifest-path packages/gui/aila.toml --target-dir "$work/build"
program="$work/build/debug/gui"
export program

status=0
env -u DISPLAY -u WAYLAND_DISPLAY GDK_BACKEND=x11 \
    "$program" --pixel-window-probe \
    > "$work/no-display.out" 2> "$work/no-display.err" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/no-display.out" ]
grep -Fxq 'uncaught exception: -19' "$work/no-display.err"

for mode in --pixel-window-probe --pixel-window-probe-150; do
    env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
        timeout 30s native/xvfb-gui.sh -a "$program" "$mode" \
        > "$work/window.out" 2> "$work/window.err"
    [ ! -s "$work/window.err" ]
    grep -Fxq 'PIXEL WINDOW PASS' "$work/window.out"
    printf 'PASS GUI pixel window %s: GTK image, GDK readback, repeat, reopen\n' "$mode"
done

env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
    timeout 20s native/xvfb-gui.sh -a sh -c '
    set -eu
    "$program" --pixel-window-input > "$1/input.out" 2> "$1/input.err" &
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
    timeout 20s native/xvfb-gui.sh -a sh -c '
    set -eu
    "$program" --pixel-window-drag-probe > "$1/drag.out" 2> "$1/drag.err" &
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
    timeout 20s native/xvfb-gui.sh -a "$program" --pixel-window-close \
    > "$work/close.out" 2> "$work/close.err"
[ ! -s "$work/close.err" ]
grep -Fxq 'PIXEL INPUT PASS' "$work/close.out"
printf 'PASS GUI pixel window close request: GTK action, Aila event\n'

mkdir -p "$work/probe/src"
cat > "$work/probe/aila.toml" <<TOML
[package]
name = "pixel-window-check"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes", "std/bytes"]
[dependencies]
gui = { path = "$PWD/packages/gui" }
graphics = { path = "$PWD/packages/graphics" }
TOML
cat > "$work/probe/src/main.aila" <<'AILA'
import { Arguments } from "std/cli";
import { PixelFrame } from "graphics";
import { GuiEventKind, PixelWindow, PixelWindowEvent } from "gui";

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

function checkTimers() {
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
}

function checkComposition(reuseEvent: bool) {
    const window = new PixelWindow();
    (use window).open(120, 60, Bytes("Aila composition probe"));
    const slot = new PixelWindowEvent();
    let preedit = Bytes("");
    let ended = false;
    let shifted = false;
    let done = false;
    while (!done) {
        let kind = GuiEventKind.Opened;
        let text = Bytes("");
        let key = Bytes("");
        let modifiers = 0;
        let cursor = 0;
        if (reuseEvent) {
            if (!(use window).waitEvent(use slot, 1000)) { continue; }
            kind = slot.kind();
            text = (use slot).text();
            key = (use slot).key();
            modifiers = slot.modifiers();
            if (kind === GuiEventKind.CompositionChanged) { cursor = slot.compositionCursor(); }
        } else {
            const event = (use window).next();
            kind = event.kind();
            text = event.text();
            key = event.key();
            modifiers = event.modifiers();
            if (kind === GuiEventKind.CompositionChanged) { cursor = event.compositionCursor(); }
        }
        if (kind === GuiEventKind.KeyPressed && key === Bytes("F8") && modifiers % 2 === 1) {
            shifted = true;
        }
        if (kind === GuiEventKind.CompositionChanged) {
            if (text === Bytes("´") && cursor === 1) {
                preedit = text;
            } else if (text !== Bytes("") || cursor !== 0) {
                fail();
            }
        } else if (kind === GuiEventKind.CompositionEnded) {
            if (preedit !== Bytes("´")) { fail(); }
            ended = true;
        } else if (kind === GuiEventKind.TextCommitted) {
            if (!shifted || !ended || text !== Bytes("é") || preedit !== Bytes("´")) { fail(); }
            done = true;
        }
    }
    (use window).close();
    write("PIXEL COMPOSITION PASS\n");
}

function checkWheel(scaleTop: i64, scaleBottom: i64) {
    const window = new PixelWindow();
    (use window).openScaled(160, 100, Bytes("Aila wheel probe"), scaleTop, scaleBottom);
    const frame = new PixelFrame(window.surfaceWidth(), window.surfaceHeight());
    (use frame).fillOpaqueRect(0, 0, frame.width(), frame.height(), 4294967295);
    (use window).present(use frame);
    let count = 0;
    while (count < 2) {
        const event = (use window).next();
        if (event.kind() === GuiEventKind.Wheel) {
            let delta = 40;
            if (count === 1) { delta = -40; }
            if (event.x() !== 40 || event.y() !== 40 || event.wheelX() !== 0 || event.wheelY() !== delta) { fail(); }
            count = count + 1;
        }
    }
    (use window).close();
    write("PIXEL WHEEL PASS\n");
}

function checkWheelBurst() {
    const window = new PixelWindow();
    (use window).open(160, 100, Bytes("Aila wheel burst"));
    let forward = 0;
    let backward = 0;
    let pressed: bool = false;
    let released: bool = false;
    while (backward > -480) {
        const event = (use window).next();
        if (event.kind() === GuiEventKind.Wheel) {
            if (event.x() !== 40 || event.y() !== 40 || event.wheelX() !== 0) { writeError("wheel burst position or axis\n"); fail(); }
            const delta = event.wheelY();
            if (!pressed && delta > 0) { forward = forward + delta; }
            else if (released && delta < 0 && event.modifiers() % 2 === 1) { backward = backward + delta; }
            else { writeError("wheel burst direction, modifiers or click order\n"); fail(); }
        } else if (event.kind() === GuiEventKind.PointerPressed) {
            if (forward !== 480 || event.detail() !== 1 || pressed) { writeError("wheel burst distance before click\n"); fail(); }
            pressed = true;
        } else if (event.kind() === GuiEventKind.PointerReleased) {
            if (!pressed || released || event.detail() !== 1) { writeError("wheel burst click release\n"); fail(); }
            released = true;
        }
    }
    if (forward !== 480 || backward !== -480) { writeError("wheel burst distance\n"); fail(); }
    (use window).close();
    write("PIXEL WHEEL BURST PASS\n");
}

const args = new Arguments();
const mode = args.get(1);
if (mode.present() && mode.bytes() === Bytes("compose")) { checkComposition(false); }
else if (mode.present() && mode.bytes() === Bytes("compose-slot")) { checkComposition(true); }
else if (mode.present() && mode.bytes() === Bytes("wheel")) { checkWheel(1, 1); }
else if (mode.present() && mode.bytes() === Bytes("wheel-150")) { checkWheel(3, 2); }
else if (mode.present() && mode.bytes() === Bytes("wheel-burst")) { checkWheelBurst(); }
else { checkTimers(); }
AILA
native/aila build --manifest-path "$work/probe/aila.toml" --target-dir "$work/probe-build"
probe="$work/probe-build/debug/pixel-window-check"
env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
    timeout 20s native/xvfb-gui.sh -a "$probe" > "$work/timer.out" 2> "$work/timer.err"
[ ! -s "$work/timer.err" ]
grep -Fxq 'PIXEL TIMER PASS' "$work/timer.out"
printf 'PASS GUI pixel window timers: one shot, cancel, close and reopen\n'

printf '<dead_acute> <e> : "é"\n' > "$work/compose"
for mode in compose compose-slot; do
    env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 GTK_IM_MODULE=gtk-im-context-simple \
    LC_ALL=C.UTF-8 XCOMPOSEFILE="$work/compose" timeout 20s native/xvfb-gui.sh -a sh -c '
    set -eu
    "$2" "$3" > "$1/ime.out" 2> "$1/ime.err" &
    process=$!
    trap '\''kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'\'' EXIT
    window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila composition probe$")
    xmodmap -e "keycode 200 = dead_acute"
    xdotool windowfocus --sync "$window" key --delay 100 shift+F8 dead_acute e
    wait "$process"
    trap - EXIT
' sh "$work" "$probe" "$mode"
    [ ! -s "$work/ime.err" ]
    grep -Fxq 'PIXEL COMPOSITION PASS' "$work/ime.out"
    printf 'PASS GUI pixel window %s: Shift modifier, preedit, end, UTF-8 commit\n' "$mode"
done

for scale in 100 150; do
    mode=wheel
    if [ "$scale" = 150 ]; then mode=wheel-150; fi
    position=$((40 * scale / 100))
    if ! env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
        timeout 20s native/xvfb-gui.sh -a sh -c '
        set -eu
        "$1" "$2" > "$3/wheel.out" 2> "$3/wheel.err" &
        process=$!
        trap '\''kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'\'' EXIT
        window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila wheel probe$")
        xdotool windowfocus --sync "$window"
        xdotool mousemove --sync --window "$window" "$4" "$4"
        xdotool click 5 click 4
        wait "$process"
        trap - EXIT
    ' sh "$probe" "$mode" "$work" "$position"; then
        printf 'Wheel probe did not complete at %s%% scale\n' "$scale" >&2
        cat "$work/wheel.out" "$work/wheel.err" >&2
        exit 1
    fi
    [ ! -s "$work/wheel.err" ]
    grep -Fxq 'PIXEL WHEEL PASS' "$work/wheel.out"
    printf 'PASS GUI pixel window wheel %s%%: logical position and signed deltas\n' "$scale"
done

if ! env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
    timeout 20s native/xvfb-gui.sh -a sh -c '
    set -eu
    "$1" wheel-burst > "$2/wheel-burst.out" 2> "$2/wheel-burst.err" &
    process=$!
    trap '\''kill -CONT "$process" 2>/dev/null || :; kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'\'' EXIT
    window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila wheel burst$")
    xdotool windowfocus --sync "$window"
    xdotool mousemove --sync --window "$window" 40 40
    kill -STOP "$process"
    xdotool click --repeat 12 --delay 0 5 click 1 keydown shift click --repeat 12 --delay 0 4 keyup shift
    kill -CONT "$process"
    wait "$process"
    trap - EXIT
' sh "$probe" "$work"; then
    cat "$work/wheel-burst.out" "$work/wheel-burst.err" >&2
    exit 1
fi
[ ! -s "$work/wheel-burst.err" ]
grep -Fxq 'PIXEL WHEEL BURST PASS' "$work/wheel-burst.out"
printf 'PASS GTK queued wheel bursts preserve signed distance, modifiers and pointer clicks\n'
