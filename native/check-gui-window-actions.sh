#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run xdotool xprop kwin_wayland Xwayland dbus-run-session timeout

mkdir -p target
work=$(mktemp -d "$PWD/target/check-gui-window-actions.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
mkdir -m 700 "$work/config" "$work/cache" "$work/data" "$work/state"
native/aila build --manifest-path packages/gui/aila.toml --target-dir "$work/build"
export XDG_CONFIG_HOME="$work/config" XDG_CACHE_HOME="$work/cache"
export XDG_DATA_HOME="$work/data" XDG_STATE_HOME="$work/state"
export LIBGL_ALWAYS_SOFTWARE=1 AILA_WM_PROBE_DIR="$work"

cat > "$work/actions" <<'SH'
#!/bin/sh
set -eu
work=$AILA_WM_PROBE_DIR
restored_width=480
restored_height=240
GDK_BACKEND=x11 GDK_SCALE=1 "$work/build/debug/gui" --chrome-actions > "$work/app-x11.out" 2> "$work/app-x11.err" &
process=$!
trap 'kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :' EXIT
window=$(timeout 8s xdotool search --sync --onlyvisible --name '^Aila chrome$')
geometry() {
    xdotool getwindowgeometry --shell "$window" | awk -F= '
        /^X=/ { x=$2 } /^Y=/ { y=$2 } /^WIDTH=/ { w=$2 } /^HEIGHT=/ { h=$2 }
        END { printf "%d %d %d %d\n", x, y, w, h }'
}
mouse() { DISPLAY="$AILA_WM_OUTER_DISPLAY" xdotool "$@"; }
state() { xprop -id "$window" _NET_WM_STATE; }
await_state() {
    for attempt in $(seq 1 30); do
        if state | grep -Fq "$1"; then found=yes; else found=no; fi
        if [ "$found" = "$2" ]; then return; fi
        sleep .08
    done
    state >&2
    return 1
}
await_geometry() {
    for attempt in $(seq 1 30); do
        set -- $(geometry)
        if [ "$3" = "$restored_width" ] && [ "$4" = "$restored_height" ]; then return; fi
        sleep .08
    done
    geometry >&2
    return 1
}
await_geometry
sleep .35
set -- $(geometry)
mouse mousemove "$(($1 + $3 - 54))" "$(($2 + 16))" click 1
await_state _NET_WM_STATE_MAXIMIZED_HORZ yes
await_state _NET_WM_STATE_MAXIMIZED_VERT yes
sleep .25
set -- $(geometry)
mouse mousemove "$(($1 + $3 - 54))" "$(($2 + 16))" click 1
await_state _NET_WM_STATE_MAXIMIZED_HORZ no
await_geometry
printf 'PASS XWayland maximize and restore from Aila buttons\n'

before=$(geometry)
set -- $before
origin_x=$1
origin_y=$2
mouse mousemove "$((origin_x + 140))" "$((origin_y + 16))" mousedown 1
sleep .20
mouse mousemove "$((origin_x + 175))" "$((origin_y + 35))"
sleep .20
mouse mousemove "$((origin_x + 220))" "$((origin_y + 66))"
sleep .20
mouse mouseup 1
for attempt in $(seq 1 30); do
    set -- $(geometry)
    if [ "$1" -gt "$origin_x" ] && [ "$2" -gt "$origin_y" ]; then break; fi
    sleep .08
done
printf 'Move %s -> %s\n' "$before" "$(geometry)"
[ "$1" -gt "$origin_x" ] && [ "$2" -gt "$origin_y" ] &&
    [ "$3" = "$restored_width" ] && [ "$4" = "$restored_height" ]
right=$(($1 + $3 - 3))
bottom=$(($2 + $4 - 3))
mouse mousemove "$right" "$bottom" mousedown 1
sleep .20
mouse mousemove "$((right + 30))" "$((bottom + 15))"
sleep .20
mouse mousemove "$((right + 64))" "$((bottom + 38))"
sleep .20
mouse mouseup 1
for attempt in $(seq 1 30); do
    set -- $(geometry)
    if [ "$3" -gt "$restored_width" ] && [ "$4" -gt "$restored_height" ]; then break; fi
    sleep .08
done
printf 'Resized %s\n' "$(geometry)"
[ "$3" -gt "$restored_width" ] && [ "$4" -gt "$restored_height" ]

mouse mousemove "$(($1 + $3 - 90))" "$(($2 + 16))" click 1
await_state _NET_WM_STATE_HIDDEN yes
xdotool windowactivate --sync "$window"
await_state _NET_WM_STATE_HIDDEN no
printf 'PASS XWayland minimize and show\n'
mouse key alt+F4
for attempt in $(seq 1 30); do
    if ! kill -0 "$process" 2>/dev/null; then break; fi
    sleep .08
done
! kill -0 "$process" 2>/dev/null
wait "$process"
trap - EXIT
grep -Fxq 'CHROME FRAME PRESENTED' "$work/app-x11.out"
grep -Fxq 'CHROME RESIZED' "$work/app-x11.out"
grep -Fxq 'CHROME CLOSED' "$work/app-x11.out"
[ ! -s "$work/app-x11.err" ]
printf 'PASS XWayland keyboard close through KWin\n'
SH
chmod +x "$work/actions"

if ! timeout 45s native/xvfb-gui.sh -a -s '-screen 0 1700x1100x24' sh -c '
    export QT_QPA_PLATFORM=xcb AILA_WM_OUTER_DISPLAY="$DISPLAY"
    exec kwin_wayland --x11-display "$DISPLAY" --socket aila-wm-chrome \
        --width 1500 --height 1000 --xwayland --no-lockscreen --no-kactivities --inputmethod /usr/bin/true --exit-with-session "$1"
' sh "$work/actions" > "$work/kwin.log" 2>&1 ||
    ! grep -Fxq 'PASS XWayland keyboard close through KWin' "$work/kwin.log"; then
    cat "$work/kwin.log" "$work/app-x11.out" "$work/app-x11.err" >&2 || :
    exit 1
fi
grep -E '^(PASS|Move|Resized)' "$work/kwin.log"
