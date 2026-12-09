#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI Xvfb xvfb-run dbus-run-session xdotool import magick python3 timeout cmp
mkdir -p target
work=$(mktemp -d "$PWD/target/check-gui-window.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path packages/gui/aila.toml --target-dir "$work/gui"
native/aila build --manifest-path packages/graphics/aila.toml --target-dir "$work/graphics"
program="$work/gui/debug/gui"
renderer="$work/graphics/debug/graphics"

status=0
env -u DISPLAY -u WAYLAND_DISPLAY GDK_BACKEND=x11 "$program" --window \
    > "$work/no-display.out" 2> "$work/no-display.err" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/no-display.out" ]
grep -Fxq 'GUI display unavailable' "$work/no-display.err"

for scale in 100 150; do
    run="$work/$scale"
    mkdir "$run"
    if [ "$scale" = 150 ]; then
        mode=--window-150
        env -u DISPLAY -u WAYLAND_DISPLAY "$renderer" "$run/headless.png" --scale-150
    else
        mode=--window
        env -u DISPLAY -u WAYLAND_DISPLAY "$renderer" "$run/headless.png"
    fi
    magick "$run/headless.png" -depth 8 rgba:- > "$run/headless.rgba"
    env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
        timeout 30s native/xvfb-gui.sh -a -s '-screen 0 1280x800x24' sh -c '
        set -eu
        program=$1
        mode=$2
        run=$3
        scale=$4
        "$program" "$mode" > "$run/output" 2> "$run/error" &
        process=$!
        trap '"'"'kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'"'"' EXIT
        window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila GUI probe$")
        attempt=0
        while :; do
            import -window "$window" "$run/live.png"
            magick "$run/live.png" -depth 8 rgba:- > "$run/live.rgba"
            if cmp -s "$run/headless.rgba" "$run/live.rgba"; then break; fi
            attempt=$((attempt + 1))
            if [ "$attempt" -ge 60 ]; then
                echo "Reference scene differs from live window" >&2
                cat "$run/error" >&2
                exit 1
            fi
            sleep 0.1
        done
        python3 native/check-gui-clipboard.py "Буфер Aila"
        xdotool windowfocus --sync "$window"
        xdotool mousemove --window "$window" "$((100 * scale / 100))" "$((60 * scale / 100))" click 1
        xdotool type --clearmodifiers --delay 30 "Привет"
        xdotool key Escape
        wait "$process"
        trap - EXIT
    ' sh "$program" "$mode" "$run" "$scale"
    [ ! -s "$run/error" ]
    grep -Fxq 'GUI window closed and reopened' "$run/output"
    grep -Fxq 'TEXT:Привет' "$run/output"
    [ "$(grep -Fxc 'TIMER' "$run/output")" = 1 ]
    grep -Fxq 'POINTER' "$run/output"
    if [ "$scale" = 150 ]; then grep -Fxq 'SCALE' "$run/output"; fi
    printf 'PASS GUI window %s%%: exact RGBA, Cyrillic input, clipboard, timer, pointer and reopen\n' "$scale"
done

env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 timeout 20s native/xvfb-gui.sh -a sh -c '
    set -eu
    "$1" --window > "$2/forced.out" 2> "$2/forced.err" &
    process=$!
    trap '"'"'kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'"'"' EXIT
    window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila GUI probe$")
    python3 native/check-gui-clipboard.py "Буфер Aila"
    xdotool windowclose "$window"
    wait "$process"
    trap - EXIT
' sh "$program" "$work"
grep -Fxq 'NATIVE CLOSED' "$work/forced.out"
grep -Fxq 'GUI window closed and reopened' "$work/forced.out"
if grep -q 'uncaught exception' "$work/forced.err"; then cat "$work/forced.err" >&2; exit 1; fi
printf '%s\n' 'PASS GUI external destroy: Closed and reopen'
