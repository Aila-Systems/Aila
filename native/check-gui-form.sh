#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI Xvfb xvfb-run xdotool import identify magick python3 timeout
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path packages/gui/aila.toml
timeout 20s xvfb-run -a -s '-screen 0 1280x800x24' sh -c '
    set -eu
    GDK_BACKEND=x11 packages/gui/target/debug/gui --form-window > "$1/output" 2> "$1/error" &
    process=$!
    trap '"'"'kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'"'"' EXIT
    window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila form$")
    xdotool windowfocus "$window" key Tab
    sleep 0.3
    import -window "$window" "$1/focused.png"
    xdotool windowfocus "$window" key Return Escape
    wait "$process"
    trap - EXIT
' sh "$work"
[ ! -s "$work/error" ]
grep -Fxq 'SAVE' "$work/output"
grep -Fxq 'FORM CLOSED' "$work/output"
python3 - "$work/focused.png" <<'PY'
from pathlib import Path
import subprocess
import sys

image = Path(sys.argv[1])
size = subprocess.check_output(["identify", "-format", "%wx%h", str(image)], text=True)
assert size == "800x360", size
raw = subprocess.check_output(["magick", str(image), "-depth", "8", "rgb:-"])

def pixel(x, y):
    index = (y * 800 + x) * 3
    return tuple(raw[index:index + 3])

assert pixel(50, 60) == (32, 111, 183), pixel(50, 60)
assert pixel(150, 60) == (169, 190, 176), pixel(150, 60)
print("PASS GUI form: Tab focus is visible and Return activates Save")
PY
