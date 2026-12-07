#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run dbus-run-session xdotool import magick timeout cmp
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path examples/gui-purchases/aila.toml --target-dir "$work/build"
program="$work/build/debug/gui-purchases"
fixtures=${AILA_GUI_FIXTURE_DIR:-}
if [ -n "$fixtures" ]; then fixtures=$(cd "$fixtures" && pwd); fi

for scale in 100 150; do
    run="$work/$scale"
    mkdir "$run" "$run/data"
    suffix=
    if [ "$scale" = 150 ]; then suffix=-150; fi
    env -u DISPLAY -u WAYLAND_DISPLAY "$program" "--png$suffix" "$run/start.png"
    magick "$run/start.png" -depth 8 rgba:- > "$run/start.rgba"
    if ! env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
        timeout 110s native/xvfb-gui.sh -a -s '-screen 0 1600x1000x24' sh -c '
        set -eu
        run=$3
        left=$((146 * $4 / 100))
        top=$(((32 + 36) * $4 / 100))
        width=$((754 * $4 / 100))
        height=$((478 * $4 / 100))
        sideX=$((40 * $4 / 100))
        reportY=$(((32 + 50) * $4 / 100))
        process=
        finish() {
            if [ -n "$process" ]; then kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :; fi
        }
        trap finish EXIT
        capture() {
            import -window "$window" "$run/live.png"
            magick "$run/live.png" -depth 8 rgba:- > "$run/full.rgba"
            magick "$run/live.png" -crop "${width}x${height}+${left}+${top}" +repage -depth 8 rgba:- > "$run/body.rgba"
        }
        await_frame() {
            region=$1
            expected=$2
            equal=$3
            attempt=0
            while [ "$attempt" -lt 50 ]; do
                capture
                match=0
                if cmp -s "$run/$expected.rgba" "$run/$region.rgba"; then match=1; fi
                if [ "$match" -eq "$equal" ]; then return; fi
                attempt=$((attempt + 1))
                sleep .1
            done
            printf "Purchases shell %s failed at %s (equal=%s)\n" "$region" "$expected" "$equal" >&2
            exit 1
        }
        start() {
            xdotool mousemove 1540 920
            "$1" "$2" --data-dir "$run/data" >> "$run/output" 2>> "$run/error" &
            process=$!
            window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila · Закупки$")
            await_frame full start 1
            xdotool windowfocus --sync "$window"
            xdotool key Home
            await_frame full start 0
            cp "$run/body.rgba" "$run/group.rgba"
            xdotool key Down
            await_frame body group 0
            cp "$run/body.rgba" "$run/journal.rgba"
            xdotool key Return
            await_frame body journal 0
        }
        start "$1" "$2"
        cp "$run/body.rgba" "$run/original.rgba"
        xdotool key --delay 220 Insert Home
        await_frame body original 0
        cp "$run/body.rgba" "$run/draft.rgba"
        xdotool key ctrl+Tab
        await_frame body journal 1
        xdotool key Return
        await_frame body draft 1

        # A click dragged out of the system button must leave the draft open.
        closeX=$((880 * $4 / 100))
        titleY=$((16 * $4 / 100))
        bodyY=$((96 * $4 / 100))
        xdotool mousemove --window "$window" "$closeX" "$titleY" mousedown 1
        xdotool mousemove --window "$window" "$closeX" "$bodyY" mouseup 1
        xdotool key ctrl+Tab
        await_frame body journal 1
        xdotool key Return
        await_frame body draft 1
        xdotool mousemove --window "$window" "$closeX" "$titleY" click 1
        await_frame body draft 0
        xdotool key Return
        await_frame body draft 1

        xdotool key ctrl+w
        await_frame body draft 0
        xdotool key Return
        await_frame body draft 1
        xdotool key ctrl+w
        await_frame body draft 0
        xdotool key --delay 240 Tab Return
        await_frame body journal 1
        [ -s "$run/data/invoice-1.aila-data" ]
        cp "$run/data/invoice-1.aila-data" "$run/saved-document"

        xdotool key Return
        await_frame body draft 1
        xdotool key Delete
        await_frame body draft 0
        cp "$run/body.rgba" "$run/deleted.rgba"
        xdotool key ctrl+w
        await_frame body deleted 0
        xdotool key --delay 240 Tab Tab Return
        await_frame body journal 1
        cmp "$run/data/invoice-1.aila-data" "$run/saved-document"
        xdotool key Return
        await_frame body draft 1
        xdotool key Escape
        await_frame body journal 1

        xdotool mousemove --window "$window" "$sideX" "$reportY" click 1
        await_frame body journal 0
        if [ "$4" = 150 ] && [ -n "$5" ]; then cp "$run/live.png" "$5/report.png"; fi
        cp "$run/body.rgba" "$run/report.rgba"
        xdotool key equal
        await_frame body report 0
        cp "$run/body.rgba" "$run/zoom.rgba"
        xdotool key Escape
        await_frame body journal 1
        xdotool mousemove --window "$window" "$sideX" "$reportY" click 1
        await_frame body zoom 1
        xdotool key --delay 230 Escape Escape
        wait "$process"
        process=

        start "$1" "$2"
        await_frame body draft 1
        xdotool key --delay 230 Escape Escape
        wait "$process"
        process=
    ' sh "$program" "--window$suffix" "$run" "$scale" "$fixtures"; then
        cat "$run/error" "$run/output" >&2
        exit 1
    fi
    [ ! -s "$run/error" ]
    [ "$(grep -Fxc 'JOURNAL CLOSED' "$run/output")" = 2 ]
    printf 'PASS purchases shell %s%%: tab reuse, close choices, report state and on-disk reopen\n' "$scale"
done
