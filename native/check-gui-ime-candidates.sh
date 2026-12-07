#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands 'GUI X11 IME' xvfb-run dbus-run-session gdbus ibus ibus-daemon xdotool timeout python3
panel_program=${AILA_IBUS_PANEL:-/usr/libexec/ibus-ui-gtk3}
[ -x "$panel_program" ] || skip_example_check 'GUI X11 IME' 'set AILA_IBUS_PANEL to ibus-ui-gtk3'
python3 -c 'import gi; gi.require_version("IBus", "1.0"); from gi.repository import IBus' 2>/dev/null ||
    skip_example_check 'GUI X11 IME' 'missing Python IBus introspection'

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path examples/gui-form-editor/aila.toml --target-dir "$work/build"
editor="$work/build/debug/gui-form-editor"
engine="$PWD/native/fixtures/gui-ime/candidates.py"

for scale in 100 150; do
    run="$work/$scale"
    mkdir -p "$run/layout" "$run/config" "$run/cache" "$run/data"
    if ! timeout 30s native/xvfb-gui.sh -a -s '-screen 0 1600x1000x24' sh -s -- \
        "$run" "$editor" "$engine" "$panel_program" "$scale" > "$run/session.log" 2>&1 <<'SH'; then
set -eu
run=$1
editor=$2
engine=$3
panel_program=$4
scale=$5
export GDK_BACKEND=x11 GDK_SCALE=1 LC_ALL=C.UTF-8 GSETTINGS_BACKEND=memory
export XDG_SESSION_TYPE=x11 XDG_CURRENT_DESKTOP=XFCE
export XDG_CONFIG_HOME="$run/config" XDG_CACHE_HOME="$run/cache" XDG_DATA_HOME="$run/data"
export IBUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/ime-bus"
unset IBUS_USE_PORTAL
daemon_pid= engine_pid= panel_pid= editor_pid=
cleanup() {
    for pid in $editor_pid $panel_pid $engine_pid $daemon_pid; do
        kill "$pid" 2>/dev/null || :
        wait "$pid" 2>/dev/null || :
    done
}
trap cleanup EXIT

await() {
    for attempt in $(seq 1 50); do
        if "$@"; then return; fi
        sleep .1
    done
    printf 'Timed out waiting for %s\n' "$*" >&2
    return 1
}

await_bus() { ibus list-engine >/dev/null 2>&1; }
await_panel() {
    gdbus call --address "$IBUS_ADDRESS" --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus \
        --method org.freedesktop.DBus.NameHasOwner org.freedesktop.IBus.Panel | grep -qx '(true,)'
}
candidate_window() { xdotool search --onlyvisible --name '^ibus-ui-gtk3$'; }
candidate_panel_hidden() { ! candidate_window >/dev/null; }
caret_published() {
    awk '
        /member -> '\''SetCursorLocation'\''/ { cursor = 1 }
        cursor && /Body:/ {
            if ($0 ~ /, [1-9][0-9]*, [1-9][0-9]*\)$/) { found = 1; exit }
            cursor = 0
        }
        END { exit !found }
    ' "$run/editor.log"
}

ibus-daemon --address="$IBUS_ADDRESS" --desktop=xfce --panel=disable --emoji-extension=disable > "$run/ibus.log" 2>&1 &
daemon_pid=$!
await await_bus
# IBus GTK initializes its candidate text language from the active system engine.
timeout 5s ibus engine xkb:us::eng
python3 "$engine" > "$run/engine.log" 2>&1 &
engine_pid=$!
await grep -Fxq READY "$run/engine.log"
"$panel_program" > "$run/panel.log" 2>&1 &
panel_pid=$!
await await_panel

mode=--window
if [ "$scale" = 150 ]; then mode=--window-150; fi
GTK_IM_MODULE=ibus G_DBUS_DEBUG=message "$editor" "$mode" "$run/layout" > "$run/editor.log" 2> "$run/editor.err" &
editor_pid=$!
window=$(timeout 8s xdotool search --sync --onlyvisible --name '^Aila · Редактор формы$')
xdotool windowmove "$window" 200 200 windowfocus --sync "$window"
xdotool mousemove --window "$window" "$((517 * scale / 100))" "$((159 * scale / 100))" click 1
await caret_published
# Apply the engine to the focused editor context after GTK connects to IBus.
timeout 5s ibus engine aila-candidates
await candidate_panel_hidden

capture_panel() {
    xdotool key --delay 160 "$1" F8
    await candidate_at "$1" "$2"
}

candidate_at() {
    candidate=$(candidate_window) || return 1
    xdotool getwindowgeometry --shell "$candidate" > "$run/$1.geometry" || return 1
    left=$(sed -n 's/^X=//p' "$run/$1.geometry")
    [ "$left" -ge "$(($2 - 2))" ] && [ "$left" -le "$(($2 + 2))" ]
}

key=Home
logical_left=386
expected='候補二Поставщик'
if [ "$scale" = 150 ]; then
    key=End
    logical_left=456
    expected='Поставщик候補二'
fi
capture_panel "$key" "$((200 + logical_left * scale / 100))"
xdotool key 2
await candidate_panel_hidden
await grep -Fq "member -> 'CommitText'" "$run/editor.log"
xdotool windowfocus --sync "$window"
xdotool mousemove --sync --window "$window" "$((177 * scale / 100))" "$((46 * scale / 100))"
xdotool click 1
await test -s "$run/layout/purchase-form.json"
xdotool mousemove --window "$window" "$((735 * scale / 100))" "$((16 * scale / 100))" click 1
wait "$editor_pid"
editor_pid=
grep -Fxq 'FORM EDITOR CLOSED' "$run/editor.log"

python3 - "$run" "$scale" "$key" "$logical_left" "$expected" <<'PY'
import json
import re
import sys
from pathlib import Path

run = Path(sys.argv[1])
scale = int(sys.argv[2]) / 100
key, logical_x, expected = sys.argv[3], int(sys.argv[4]), sys.argv[5]
trace = (run / "editor.log").read_text()
rectangles = [tuple(map(int, fields)) for fields in re.findall(
    r"member -> 'SetCursorLocation'[^=]*?Body: \((-?\d+), (-?\d+), (\d+), (\d+)\)", trace
)]
geometry = dict(line.split("=", 1) for line in (run / f"{key}.geometry").read_text().splitlines())
x, y = int(geometry["X"]), int(geometry["Y"])
assert int(geometry["WIDTH"]) > 1 and int(geometry["HEIGHT"]) > 1, geometry
matching = [(left, top, width, height) for left, top, width, height in rectangles
            if width and height and abs(left - (200 + logical_x * scale)) <= 2
            and abs(top - (200 + 154 * scale)) <= 2]
assert any(abs(x - left) <= 2 and abs(y - (top + height)) <= 2
           for left, top, _, height in matching), (key, geometry, matching, rectangles)

layout = json.loads((run / "layout/purchase-form.json").read_text())
assert layout["caption"] == expected, layout
assert trace.count("member -> 'CommitText'") == 1
print(f"PASS X11 IBus {int(scale * 100)}%: candidate at {(x, y)} after {key}, selected text saved once")
PY
SH
        for log in session.log ibus.log engine.log panel.log editor.err; do
            if [ -f "$run/$log" ]; then tail -40 "$run/$log" >&2; fi
        done
        for geometry in "$run"/*.geometry; do
            if [ -f "$geometry" ]; then cat "$geometry" >&2; fi
        done
        exit 1
    fi
    grep '^PASS X11 IBus' "$run/session.log"
done
