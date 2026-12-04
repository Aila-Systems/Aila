#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI Xvfb xvfb-run xdotool import identify magick python3 timeout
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
    GDK_BACKEND=x11 python3 native/check-gui-clipboard.py "Буфер Aila"
    xdotool windowfocus "$window" type --clearmodifiers --delay 30 "Привет"
    xdotool windowfocus "$window" key Escape
    wait "$process"
    trap - EXIT
' sh "$work"
[ ! -s "$work/error" ]
grep -Fxq 'GUI window closed and reopened' "$work/output"
grep -Fxq 'TEXT:Привет' "$work/output"
grep -Fxq 'TIMER' "$work/output"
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
timeout 20s xvfb-run -a -s '-screen 0 1280x800x24' sh -c '
    set -eu
    GDK_BACKEND=x11 packages/gui/target/debug/gui --window-150 > "$1/scaled.out" 2> "$1/scaled.err" &
    process=$!
    trap '"'"'kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'"'"' EXIT
    window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila GUI probe$")
    sleep 1
    import -window "$window" "$1/scaled.png"
    xdotool mousemove --window "$window" 150 90 click 1
    xdotool windowfocus "$window" key Escape
    wait "$process"
    trap - EXIT
' sh "$work"
[ ! -s "$work/scaled.err" ]
grep -Fxq 'POINTER' "$work/scaled.out"
grep -Fxq 'SCALE' "$work/scaled.out"
grep -Fxq 'GUI window closed and reopened' "$work/scaled.out"
python3 - "$work/live.png" packages/gui/fixtures/reference.png <<'PY'
from pathlib import Path
import subprocess
import sys

image = Path(sys.argv[1])
size = subprocess.check_output(["identify", "-format", "%wx%h", str(image)], text=True)
assert size == "480x240", size
raw = subprocess.check_output(["magick", str(image), "-depth", "8", "rgb:-"])
reference = subprocess.check_output(["magick", sys.argv[2], "-depth", "8", "rgb:-"])

def pixel(x, y):
    index = (y * 480 + x) * 3
    return tuple(raw[index:index + 3])

assert pixel(0, 0) == (238, 243, 239), pixel(0, 0)
assert pixel(100, 180) == (255, 255, 255), pixel(100, 180)
assert pixel(440, 200) == (214, 226, 217), pixel(440, 200)
assert pixel(450, 200) == (238, 243, 239), pixel(450, 200)
dark = sum(all(component < 100 for component in pixel(x, y))
           for y in range(64, 105) for x in range(56, 320))
assert dark > 100, dark
def bounds(data):
    points = [(x, y) for y in range(64, 120) for x in range(56, 400)
              if max(data[(y * 480 + x) * 3:(y * 480 + x) * 3 + 3]) < 100]
    return min(x for x, _ in points), min(y for _, y in points), max(x for x, _ in points), max(y for _, y in points)
assert all(abs(a - b) <= 1 for a, b in zip(bounds(raw), bounds(reference))), (bounds(raw), bounds(reference))
print("PASS GUI window: live pixels, Cyrillic text, Escape, forced close and reopen")
PY
python3 - "$work/scaled.png" packages/gui/fixtures/reference-150.png <<'PY'
from pathlib import Path
import subprocess
import sys

image = Path(sys.argv[1])
size = subprocess.check_output(["identify", "-format", "%wx%h", str(image)], text=True)
assert size == "720x360", size
raw = subprocess.check_output(["magick", str(image), "-depth", "8", "rgb:-"])
reference = subprocess.check_output(["magick", sys.argv[2], "-depth", "8", "rgb:-"])

def pixel(x, y):
    index = (y * 720 + x) * 3
    return tuple(raw[index:index + 3])

assert pixel(0, 0) == (238, 243, 239), pixel(0, 0)
assert pixel(150, 270) == (255, 255, 255), pixel(150, 270)
assert pixel(660, 300) == (214, 226, 217), pixel(660, 300)
assert pixel(675, 300) == (238, 243, 239), pixel(675, 300)
def bounds(data):
    points = [(x, y) for y in range(90, 180) for x in range(80, 600)
              if max(data[(y * 720 + x) * 3:(y * 720 + x) * 3 + 3]) < 100]
    return min(x for x, _ in points), min(y for _, y in points), max(x for x, _ in points), max(y for _, y in points)
assert all(abs(a - b) <= 1 for a, b in zip(bounds(raw), bounds(reference))), (bounds(raw), bounds(reference))
print("PASS GUI 150%: 720x360 pixels and logical pointer coordinates")
PY
