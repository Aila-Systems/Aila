#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run dbus-run-session xdotool import magick timeout cmp
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path examples/gui-purchases/aila.toml --target-dir "$work/build"
program="$work/build/debug/gui-purchases"

for scale in 100 150; do
    run="$work/$scale"
    mkdir "$run"
    suffix=
    if [ "$scale" = 150 ]; then suffix=-150; fi
    env -u DISPLAY -u WAYLAND_DISPLAY "$program" "--png$suffix" "$run/start.png"
    magick "$run/start.png" -depth 8 rgba:- > "$run/start.rgba"
    if ! env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
        timeout 65s native/xvfb-gui.sh -a -s '-screen 0 1600x1000x24' sh -c '
        set -eu
        run=$3
        left=$((146 * $4 / 100))
        top=$(((32 + 36) * $4 / 100))
        width=$((754 * $4 / 100))
        height=$((478 * $4 / 100))
        "$1" "$2" > "$run/output" 2> "$run/error" &
        process=$!
        trap '"'"'kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'"'"' EXIT
        window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila · Закупки$")
        capture() {
            import -window "$window" "$run/live.png"
            magick "$run/live.png" -depth 8 rgba:- > "$run/live.rgba"
            magick "$run/live.png" -crop "${width}x${height}+${left}+${top}" +repage -depth 8 rgba:- > "$run/body.rgba"
        }
        await_frame() {
            expected=$1
            equality=$2
            image=${3:-live}
            attempt=0
            while [ "$attempt" -lt 50 ]; do
                capture
                match=0
                if cmp -s "$run/$expected.rgba" "$run/$image.rgba"; then match=1; fi
                if [ "$match" -eq "$equality" ]; then return; fi
                attempt=$((attempt + 1))
                sleep 0.12
            done
            printf "Journal frame failed expectation %s (equal=%s)\n" "$expected" "$equality" >&2
            exit 1
        }
        changed_to() {
            old=$1
            new=$2
            await_frame "$old" 0
            cp "$run/live.rgba" "$run/$new.rgba"
        }
        await_frame start 1
        xdotool windowfocus --sync "$window"
        xdotool key ctrl+f
        changed_to start focus
        xdotool type --clearmodifiers --delay 100 "вос"
        changed_to focus search
        xdotool key F2
        changed_to search filtered-out
        xdotool key F2
        changed_to filtered-out filtered
        xdotool key F3
        changed_to filtered descending
        xdotool key F3
        changed_to descending amount
        xdotool key Return
        changed_to amount focused-table
        xdotool key Return
        changed_to focused-table collapsed
        xdotool key Return
        await_frame focused-table 1
        xdotool key Down
        changed_to focused-table selected
        xdotool key Page_Down
        changed_to selected scrolled-y
        xdotool key Right
        changed_to scrolled-y next-column
        xdotool key Right
        changed_to next-column amount-column
        xdotool key Right
        changed_to amount-column before-card
        cp "$run/body.rgba" "$run/before-card-body.rgba"
        xdotool key Return
        changed_to before-card invoice
        xdotool key Escape
        await_frame before-card-body 1 body
        xdotool key Escape
        wait "$process"
        trap - EXIT
    ' sh "$program" "--window$suffix" "$run" "$scale"; then
        cat "$run/error" "$run/output" >&2
        exit 1
    fi
    [ ! -s "$run/error" ]
    grep -Fxq 'JOURNAL CLOSED' "$run/output"
    printf 'PASS journal %s%%: search, supplier filter, sorting, group collapse and exact return from invoice\n' "$scale"
done
