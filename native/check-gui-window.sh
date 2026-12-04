#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI Xvfb xvfb-run xdotool import identify convert python3 timeout
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path packages/gui/aila.toml
status=0
env -u DISPLAY -u WAYLAND_DISPLAY GDK_BACKEND=x11 packages/gui/target/debug/gui --window \
    > "$work/no-display.out" 2> "$work/no-display.err" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/no-display.out" ]
grep -Fxq 'GUI display unavailable' "$work/no-display.err"
timeout 20s xvfb-run -a sh -c '
    set -eu
    GDK_BACKEND=x11 packages/gui/target/debug/gui --window > "$1/output" 2> "$1/error" &
    process=$!
    trap '"'"'kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'"'"' EXIT
    window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila GUI probe$")
    sleep 1
    import -window "$window" "$1/live.png"
    xdotool windowfocus "$window" type --clearmodifiers --delay 30 'Привет'
    xdotool windowfocus "$window" key Escape
    wait "$process"
    trap - EXIT
' sh "$work"
[ ! -s "$work/error" ]
grep -Fxq 'GUI window closed and reopened' "$work/output"
grep -Fxq 'TEXT:Привет' "$work/output"
timeout 20s xvfb-run -a sh -c '
    set -eu
    GDK_BACKEND=x11 packages/gui/target/debug/gui --window > "$1/forced.out" 2> "$1/forced.err" &
    process=$!
    trap '"'"'kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'"'"' EXIT
    window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila GUI probe$")
    xdotool windowclose "$window"
    wait "$process"
    trap - EXIT
' sh "$work"
grep -Fxq 'GUI window closed and reopened' "$work/forced.out"
if grep -q 'uncaught exception' "$work/forced.err"; then cat "$work/forced.err"; exit 1; fi
python3 - "$work/live.png" <<'PY'
from pathlib import Path
import subprocess
import sys

image = Path(sys.argv[1])
size = subprocess.check_output(["identify", "-format", "%wx%h", str(image)], text=True)
assert size == "480x240", size
raw = subprocess.check_output(["convert", str(image), "-depth", "8", "rgb:-"])

def pixel(x, y):
    index = (y * 480 + x) * 3
    return tuple(raw[index:index + 3])

assert pixel(0, 0) == (238, 243, 239), pixel(0, 0)
assert pixel(100, 180) == (255, 255, 255), pixel(100, 180)
dark = sum(all(component < 100 for component in pixel(x, y))
           for y in range(64, 105) for x in range(56, 320))
assert dark > 100, dark
print("PASS GUI window: live pixels, Cyrillic text, Escape, forced close and reopen")
PY
