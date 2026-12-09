#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands "GUI multiwindow" xvfb-run xdotool xprop kwin_wayland Xwayland dbus-run-session timeout

mkdir -p target/aila-ui/desktop
work=$(mktemp -d "$PWD/target/aila-ui/desktop/multiwindow.XXXXXXXX")
mkdir -m 700 "$work/config" "$work/cache" "$work/data" "$work/state"
mkdir -p "$work/probe/src"
cp native/fixtures/gui-multiwindow.aila "$work/probe/src/main.aila"
cat > "$work/probe/aila.toml" <<'TOML'
[package]
name = "aila-gui-multiwindow"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/bytes", "std/ffi-bytes"]

[dependencies]
graphics = { path = "../../../../../packages/graphics" }
gui = { path = "../../../../../packages/gui" }
TOML
native/aila build --manifest-path "$work/probe/aila.toml" --target-dir "$work/build"
export XDG_CONFIG_HOME="$work/config" XDG_CACHE_HOME="$work/cache"
export XDG_DATA_HOME="$work/data" XDG_STATE_HOME="$work/state"
export LIBGL_ALWAYS_SOFTWARE=1 AILA_MULTIWINDOW_PROBE="$work"

cat > "$work/actions" <<'SH'
#!/bin/sh
set -eu
work=$AILA_MULTIWINDOW_PROBE
probe="$work/build/debug/aila-gui-multiwindow"
GDK_BACKEND=x11 GDK_SCALE=1 "$probe" "$@" > "$work/app.out" 2> "$work/app.err" &
process=$!
trap 'kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :' EXIT
first=$(timeout 8s xdotool search --sync --onlyvisible --name '^Aila first fixture$')
second=$(timeout 8s xdotool search --sync --onlyvisible --name '^Aila second fixture$')
first_key() {
    xdotool windowactivate --sync "$first"
    DISPLAY="$AILA_MULTIWINDOW_OUTER_DISPLAY" xdotool key "$1"
}
frame() { xprop -id "$1" _NET_FRAME_EXTENTS; }
state() { xprop -id "$1" _NET_WM_STATE; }
await_frame() {
    for attempt in $(seq 1 36); do
        extent=$(frame "$1")
        case "$extent" in
            *' = 0, 0, 0, 0') found=custom;;
            *' = '*) found=system;;
            *)
                found=pending
                hints=$(xprop -id "$1" _MOTIF_WM_HINTS)
                case "$hints" in *'= 0x2, 0x0, 0x0,'*) found=custom;; esac
                ;;
        esac
        if [ "$found" = "$2" ]; then return; fi
        sleep .08
    done
    printf 'Expected %s frame on %s\n' "$2" "$1" >&2
    frame "$1" >&2
    xprop -id "$1" _MOTIF_WM_HINTS >&2
    return 1
}
await_state() {
    for attempt in $(seq 1 36); do
        if state "$1" | grep -Fq "$2"; then found=yes; else found=no; fi
        if [ "$found" = "$3" ]; then return; fi
        sleep .08
    done
    state "$1" >&2
    return 1
}
await_frame "$first" system
await_frame "$second" custom
printf 'PASS both windows opened with their configured frames\n'
first_key c
first_key t
await_frame "$first" custom
await_frame "$second" system
printf 'PASS both frames changed independently with the original native IDs\n'
first_key m
await_state "$first" _NET_WM_STATE_MAXIMIZED_VERT yes
first_key t
await_state "$first" _NET_WM_STATE_MAXIMIZED_VERT yes
await_frame "$second" custom
first_key u
await_state "$first" _NET_WM_STATE_MAXIMIZED_VERT no
await_frame "$first" system
printf 'PASS switching while maximized preserves the restorable window state\n'
first_key h
for attempt in $(seq 1 30); do
    if ! xdotool search --onlyvisible --name '^Aila second fixture$' > /dev/null; then break; fi
    sleep .08
done
! xdotool search --onlyvisible --name '^Aila second fixture$' > /dev/null
first_key s
shown=$(timeout 4s xdotool search --sync --onlyvisible --name '^Aila second fixture$')
[ "$shown" = "$second" ]
printf 'PASS hide and show preserve the second window identity\n'
xdotool windowactivate --sync "$second"
DISPLAY="$AILA_MULTIWINDOW_OUTER_DISPLAY" xdotool key alt+F4
for attempt in $(seq 1 30); do
    if ! xdotool search --onlyvisible --name '^Aila second fixture$' > /dev/null; then break; fi
    sleep .08
done
! xdotool search --onlyvisible --name '^Aila second fixture$' > /dev/null
first_key r
reopened=$(timeout 4s xdotool search --sync --onlyvisible --name '^Aila second fixture$')
[ "$reopened" != "$second" ]
first_key q
wait "$process"
trap - EXIT
grep -Fxq 'MULTIWINDOW FRAMES PASS' "$work/app.out"
grep -Fxq 'MULTIWINDOW SECOND CLOSED' "$work/app.out"
grep -Fxq 'MULTIWINDOW SECOND REOPENED' "$work/app.out"
grep -Fxq 'MULTIWINDOW FINISHED' "$work/app.out"
[ ! -s "$work/app.err" ]
printf 'PASS separate window frames, timers, close and reopen\n'
SH
chmod +x "$work/actions"

for scale in 100 150; do
    if [ "$scale" -eq 100 ]; then options=--100; else options=--150; fi
    if ! timeout 45s native/xvfb-gui.sh -a -s '-screen 0 1700x1100x24' sh -c '
        export QT_QPA_PLATFORM=xcb AILA_MULTIWINDOW_OUTER_DISPLAY="$DISPLAY"
        exec kwin_wayland --x11-display "$DISPLAY" --socket aila-wm-multiwindow \
            --width 1500 --height 1000 --xwayland --no-lockscreen --no-kactivities \
            --inputmethod /usr/bin/true --exit-with-session "$1 $2"
    ' sh "$work/actions" "$options" > "$work/kwin-$scale.log" 2>&1 ||
        ! grep -Fxq 'PASS separate window frames, timers, close and reopen' "$work/kwin-$scale.log"; then
        cat "$work/kwin-$scale.log" "$work/app.out" "$work/app.err" >&2 || :
        exit 1
    fi
    printf '%s%% GTK/XWayland\n' "$scale"
    grep '^PASS ' "$work/kwin-$scale.log"
done
