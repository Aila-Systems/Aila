#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run dbus-run-session xdotool xmodmap import magick timeout python3 cmp
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

native/aila build --manifest-path examples/gui-form-editor/aila.toml --target-dir "$work/editor"
native/aila build --manifest-path examples/gui-purchases/aila.toml --target-dir "$work/purchases"
editor="$work/editor/debug/gui-form-editor"
purchases="$work/purchases/debug/gui-purchases"
fixtures=${AILA_GUI_FIXTURE_DIR:-}
if [ -n "$fixtures" ]; then fixtures=$(cd "$fixtures" && pwd); fi
printf '<dead_acute> <e> : "é" U00E9\n' > "$work/compose"

for scale in 100 150; do
    run="$work/$scale"
    mkdir "$run" "$run/layout"
    suffix=
    if [ "$scale" = 150 ]; then suffix=-150; fi
    env -u DISPLAY -u WAYLAND_DISPLAY "$editor" "--png$suffix" "$run/layout" "$run/start.png"
    magick "$run/start.png" -depth 8 rgba:- > "$run/start.rgba"
    if ! env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 LC_ALL=C.UTF-8 XCOMPOSEFILE="$work/compose" \
        timeout 100s native/xvfb-gui.sh -a -s '-screen 0 1600x1000x24' sh -s -- \
        "$editor" "$purchases" "$suffix" "$run" "$scale" "$fixtures" <<'SH'
set -eu
editor=$1
purchases=$2
suffix=$3
run=$4
scale=$5
directory="$run/layout"
layout="$directory/purchase-form.json"
inset=$((2 * scale / 100))
editor_width=$(((754 - 4) * scale / 100))
requisites_height=$((28 * scale / 100))
editor_top=$(((32 + 320) * scale / 100))
client_left=$((146 * scale / 100))
client_top=$(((32 + 72) * scale / 100))
body_top=$(((32 + 36) * scale / 100))
body_height=$((478 * scale / 100))
process=
owner=
cleanup() {
    if [ -n "$owner" ]; then
        kill "$owner" 2>/dev/null || :
        wait "$owner" 2>/dev/null || :
    fi
    if [ -n "$process" ]; then
        kill "$process" 2>/dev/null || :
        wait "$process" 2>/dev/null || :
    fi
}
trap cleanup EXIT

start_editor() {
    xdotool mousemove 1540 920
    "$editor" "--window$suffix" "$directory" >> "$run/editor.log" 2>> "$run/editor.err" &
    process=$!
    window=$(timeout 8s xdotool search --sync --onlyvisible --name '^Aila · Редактор формы$')
    xdotool windowfocus --sync "$window"
}

close_editor() {
    xdotool mousemove --window "$window" "$((735 * scale / 100))" "$((16 * scale / 100))" click 1
    wait "$process"
    process=
}

click_at() {
    xdotool mousemove --window "$window" "$(($1 * scale / 100))" "$(((32 + $2) * scale / 100))" click 1
}

capture() { import -window "$window" "$run/live.png"; }

capture_area() {
    comparison=${5:-equal}
    for attempt in $(seq 1 50); do
        capture
        magick "$run/live.png" -crop "$editor_width"x"$3"+"$(($1 + inset))"+"$2" +repage \
            -depth 8 rgba:- > "$run/area.rgba"
        if [ "$4" = any ]; then return; fi
        if cmp -s "$4" "$run/area.rgba"; then
            if [ "$comparison" = equal ]; then return; fi
        elif [ "$comparison" = different ]; then return
        fi
        sleep .1
    done
    printf 'Form area %s,%s %s px high failed comparison %s\n' "$1" "$2" "$3" "$comparison" >&2
    return 1
}

start_editor
for attempt in $(seq 1 50); do
    capture
    magick "$run/live.png" -depth 8 rgba:- > "$run/live.rgba"
    if cmp -s "$run/start.rgba" "$run/live.rgba"; then break; fi
    sleep .1
done
cmp "$run/start.rgba" "$run/live.rgba"
click_at 520 130
xmodmap -e 'keycode 200 = dead_acute'
python3 native/check-gui-clipboard.py --own 'Контрагент е́' > "$run/clipboard.log" 2> "$run/clipboard.err" &
owner=$!
for attempt in $(seq 1 50); do
    if grep -Fxq READY "$run/clipboard.log"; then break; fi
    sleep .1
done
grep -Fxq READY "$run/clipboard.log"
xdotool key --delay 240 ctrl+a ctrl+v End dead_acute e ctrl+a ctrl+c
for attempt in $(seq 1 50); do
    copied=$(python3 native/check-gui-clipboard.py --read 2>/dev/null || :)
    if [ "$copied" = 'Контрагент е́é' ]; then break; fi
    sleep .1
done
[ "$copied" = 'Контрагент е́é' ]
kill "$owner" 2>/dev/null || :
wait "$owner" 2>/dev/null || :
owner=
click_at 520 170
click_at 520 210
xdotool key ctrl+s
for attempt in $(seq 1 50); do
    if [ -s "$layout" ]; then break; fi
    sleep .1
done
python3 - "$layout" <<'PY'
import json
import sys
with open(sys.argv[1], encoding="utf-8") as file:
    data = json.load(file)
assert data == {
    "format": 1, "element": 4, "field": "supplier", "caption": "Контрагент е́é",
    "required": False, "supplierFirst": False,
}, data
PY
"$editor" "--png$suffix" "$directory" "$run/saved.png"
magick "$run/saved.png" -crop "${editor_width}x${requisites_height}+${inset}+${editor_top}" +repage \
    -depth 8 rgba:- > "$run/edited.rgba"
capture_area 0 "$editor_top" "$requisites_height" "$run/edited.rgba"
close_editor
start_editor
capture_area 0 "$editor_top" "$requisites_height" "$run/edited.rgba"
if [ "$scale" = 150 ] && [ -n "$6" ]; then cp "$run/live.png" "$6/form-editor.png"; fi

cp "$layout" "$run/good.json"
python3 - "$layout" <<'PY'
import json
import sys
from pathlib import Path
path = Path(sys.argv[1])
data = json.loads(path.read_text())
data["field"] = "warehouse"
path.write_text(json.dumps(data))
PY
cp "$layout" "$run/invalid.json"
xdotool key ctrl+r
for attempt in $(seq 1 50); do
    if grep -Fq 'элемент 4, поле warehouse' "$run/editor.err"; then break; fi
    sleep .1
done
grep -Fq 'элемент 4, поле warehouse' "$run/editor.err"
capture_area 0 "$editor_top" "$requisites_height" "$run/edited.rgba"
cmp "$layout" "$run/invalid.json"
cp "$run/good.json" "$layout"
close_editor

xdotool mousemove 1540 920
"$purchases" "--window$suffix" --form-dir "$directory" > "$run/purchases.log" 2> "$run/purchases.err" &
process=$!
window=$(timeout 8s xdotool search --sync --onlyvisible --name '^Aila · Закупки$')
xdotool windowfocus --sync "$window"
xdotool key --delay 320 Home Down Return
capture_area "$client_left" "$client_top" "$requisites_height" "$run/edited.rgba"
capture_area "$client_left" "$body_top" "$body_height" any
cp "$run/area.rgba" "$run/unmodified-card.rgba"
xdotool key --delay 250 Insert Home
capture_area "$client_left" "$body_top" "$body_height" "$run/unmodified-card.rgba" different
cp "$run/area.rgba" "$run/draft.rgba"
xdotool key ctrl+Tab
capture_area "$client_left" "$body_top" "$body_height" "$run/draft.rgba" different
xdotool key Return
capture_area "$client_left" "$body_top" "$body_height" "$run/draft.rgba"
xdotool key --delay 300 ctrl+s Escape Escape Escape
wait "$process"
process=
trap - EXIT
[ ! -s "$run/purchases.err" ]
SH
    then
        cat "$run/editor.err" "$run/editor.log" "$run/purchases.err" >&2 2>/dev/null || :
        exit 1
    fi
    printf 'PASS form editor %s%%: saved restart, rejected binding, matching requisites and retained draft\n' "$scale"
done
