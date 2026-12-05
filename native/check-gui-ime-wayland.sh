#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run xdotool kwin_wayland dbus-run-session ibus ibus-daemon wl-copy wl-paste timeout python3

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path examples/gui-form-editor/aila.toml --target-dir "$work/build"

cat > "$work/actions" <<'SH'
#!/bin/sh
set -eu
program=$AILA_IME_PROGRAM
run=$AILA_IME_RUN
scale=$AILA_IME_SCALE
export IBUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/ime-bus"
unset IBUS_USE_PORTAL
env -u DISPLAY GDK_BACKEND=wayland ibus-daemon --address="$IBUS_ADDRESS" \
    --panel=disable --emoji-extension=disable > "$run/ibus.log" 2>&1 &
ibus_pid=$!
app=
owner=
cleanup() {
    if [ -n "$owner" ]; then kill "$owner" 2>/dev/null || :; wait "$owner" 2>/dev/null || :; fi
    if [ -n "$app" ]; then kill "$app" 2>/dev/null || :; wait "$app" 2>/dev/null || :; fi
    kill "$ibus_pid" 2>/dev/null || :
    wait "$ibus_pid" 2>/dev/null || :
}
trap cleanup EXIT
for attempt in $(seq 1 36); do
    if ibus list-engine > "$run/engines" 2>/dev/null; then break; fi
    sleep .1
done
grep -q 'hangul -' "$run/engines"

mode=--window
if [ "$scale" = 150 ]; then mode=--window-150; fi
env -u DISPLAY GDK_BACKEND=wayland GDK_SCALE=1 GTK_IM_MODULE=ibus G_DBUS_DEBUG=message \
    "$program" "$mode" "$run/layout" > "$run/app.log" 2> "$run/app.err" &
app=$!
for attempt in $(seq 1 50); do
    if grep -Fq "member -> 'FocusIn'" "$run/app.log"; then break; fi
    sleep .1
done
grep -Fq "member -> 'FocusIn'" "$run/app.log"
mouse() { DISPLAY="$AILA_WM_OUTER_DISPLAY" xdotool "$@"; }
left=$(((1500 - 754 * scale / 100) / 2))
top=$(((1000 - 462 * scale / 100) / 2))
mouse mousemove "$((left + 517 * scale / 100))" "$((top + 159 * scale / 100))" click 1
mouse key --delay 160 Home End
sleep .3
timeout 12s ibus engine hangul
sleep .25
mouse key --delay 140 ctrl+a shift+space r k s k space
sleep .3
mouse mousemove "$((left + 177 * scale / 100))" "$((top + 46 * scale / 100))" click 1
for attempt in $(seq 1 50); do
    if [ -s "$run/layout/purchase-form.json" ]; then break; fi
    sleep .1
done
cp "$run/layout/purchase-form.json" "$run/hangul.json"

timeout 12s ibus engine xkb:us::eng
incoming="е́🙂 Контрагент"
env -u DISPLAY wl-copy --foreground --type 'text/plain;charset=utf-8' "$incoming" > "$run/clipboard.log" 2>&1 &
owner=$!
sleep .4
mouse mousemove "$((left + 517 * scale / 100))" "$((top + 159 * scale / 100))" click 1
mouse key --delay 180 ctrl+a ctrl+v End x ctrl+a ctrl+c
expected="${incoming}x"
for attempt in $(seq 1 24); do
    copied=$(timeout 1s env -u DISPLAY wl-paste --no-newline 2>/dev/null || :)
    if [ "$copied" = "$expected" ]; then break; fi
    sleep .1
done
[ "$copied" = "$expected" ]
mouse mousemove "$((left + 177 * scale / 100))" "$((top + 46 * scale / 100))" click 1
for attempt in $(seq 1 50); do
    if [ "$(grep -Fxc 'LAYOUT SAVED' "$run/app.log")" -eq 2 ]; then break; fi
    sleep .1
done
mouse key alt+F4
wait "$app"
app=
grep -Fxq 'FORM EDITOR CLOSED' "$run/app.log"
python3 - "$run" "$scale" "$expected" <<'PY'
import json
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
scale = int(sys.argv[2]) / 100
trace = (root / "app.log").read_text()
values = re.findall(
    r"member -> 'SetCursorLocationRelative'[^=]*?Body: \((-?\d+), (-?\d+), (\d+), (\d+)\)", trace
)
rectangles = [tuple(map(int, value)) for value in values]
visible = [r for r in rectangles if r[2] > 0 and r[3] > 0]
for logical_x in (386, 456):
    assert any(abs(x - logical_x * scale) <= 1 and abs(y - 154 * scale) <= 1
               and abs(h - 18 * scale) <= 2 for x, y, w, h in visible), rectangles
assert (0, 0, 0, 0) in rectangles, rectangles
assert "member -> 'UpdatePreeditTextWithMode'" in trace
assert "member -> 'CommitText'" in trace
layout = json.loads((root / "hangul.json").read_text())
assert layout["caption"] == "가나 ", layout
layout = json.loads((root / "layout/purchase-form.json").read_text())
assert layout["caption"] == sys.argv[3], layout
PY
printf 'PASS Wayland IBus %s%%: caret, Hangul composition and external clipboard saved\n' "$scale"
SH
chmod +x "$work/actions"
export AILA_IME_PROGRAM="$work/build/debug/gui-form-editor" LIBGL_ALWAYS_SOFTWARE=1 LC_ALL=C.UTF-8
unset WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS
for scale in 100 150; do
    export AILA_IME_SCALE=$scale AILA_IME_RUN="$work/$scale"
    mkdir -m 700 "$AILA_IME_RUN"
    export XDG_RUNTIME_DIR="$AILA_IME_RUN/runtime" XDG_CONFIG_HOME="$AILA_IME_RUN/config"
    export XDG_CACHE_HOME="$AILA_IME_RUN/cache" XDG_DATA_HOME="$AILA_IME_RUN/data" XDG_STATE_HOME="$AILA_IME_RUN/state"
    mkdir -m 700 "$XDG_RUNTIME_DIR" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_DATA_HOME" "$XDG_STATE_HOME" "$AILA_IME_RUN/layout"
    if ! timeout 45s xvfb-run -a -s '-screen 0 1700x1100x24' sh -c '
        export QT_QPA_PLATFORM=xcb AILA_WM_OUTER_DISPLAY="$DISPLAY"
        exec dbus-run-session -- kwin_wayland --x11-display "$DISPLAY" --socket aila-ime \
            --width 1500 --height 1000 --no-lockscreen --no-kactivities --exit-with-session "$1"
    ' sh "$work/actions" > "$AILA_IME_RUN/kwin.log" 2>&1 ||
        ! grep -Fq "PASS Wayland IBus $scale%" "$AILA_IME_RUN/kwin.log"; then
        tail -40 "$AILA_IME_RUN/kwin.log" >&2
        cat "$AILA_IME_RUN/app.err" >&2 2>/dev/null || :
        exit 1
    fi
    grep "^PASS Wayland IBus $scale%" "$AILA_IME_RUN/kwin.log"
done
