#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run dbus-run-session xdotool import magick timeout cmp
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path examples/gui-grid/aila.toml --target-dir "$work/build"
program="$work/build/debug/gui-grid"

for scale in 100 150; do
    run="$work/$scale"
    mkdir "$run"
    suffix=
    if [ "$scale" = 150 ]; then suffix=-150; fi
    env -u DISPLAY -u WAYLAND_DISPLAY "$program" "--png$suffix" "$run/start.png"
    env -u DISPLAY -u WAYLAND_DISPLAY "$program" "--end-png$suffix" "$run/end.png"
    magick "$run/start.png" -depth 8 rgba:- > "$run/start.rgba"
    magick "$run/end.png" -depth 8 rgba:- > "$run/end.rgba"
    pinned_width=$((92 * scale / 100))
    header_height=$((32 * scale / 100))
    magick "$run/start.png" -crop "$pinned_width"x"$header_height"+0+0 +repage -depth 8 rgba:- > "$run/pinned-start.rgba"
    magick "$run/end.png" -crop "$pinned_width"x"$header_height"+0+0 +repage -depth 8 rgba:- > "$run/pinned-end.rgba"
    cmp "$run/pinned-start.rgba" "$run/pinned-end.rgba"
    if cmp -s "$run/start.rgba" "$run/end.rgba"; then
        echo 'Grid beginning and end rendered identically' >&2
        exit 1
    fi
    env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
        timeout 40s native/xvfb-gui.sh -a -s '-screen 0 1600x1000x24' sh -c '
        set -eu
        run=$3
        "$1" "$2" > "$run/output" 2> "$run/error" &
        process=$!
        trap '"'"'kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'"'"' EXIT
        window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila Grid$")
        compare_frame() {
            expected=$1
            attempt=0
            while [ "$attempt" -lt 50 ]; do
                import -window "$window" "$run/live.png"
                magick "$run/live.png" -depth 8 rgba:- > "$run/live.rgba"
                if cmp -s "$run/$expected.rgba" "$run/live.rgba"; then return; fi
                attempt=$((attempt + 1))
                sleep 0.1
            done
            printf "Grid did not match the %s frame\n" "$expected" >&2
            cat "$run/error" >&2
            exit 1
        }
        compare_frame start
        xdotool windowfocus --sync "$window"
        xdotool key --delay 160 End Right Right Right
        compare_frame end
        xdotool key Escape
        wait "$process"
        trap - EXIT
    ' sh "$program" "--window$suffix" "$run"
    [ ! -s "$run/error" ]
    grep -Fxq 'GRID CLOSED' "$run/output"
    printf 'PASS Grid %s%%: exact PNG parity, keyboard to row 10000 and fixed header during horizontal reveal\n' "$scale"
done
