#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run dbus-run-session xdotool import magick timeout cmp python3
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
        timeout 90s native/xvfb-gui.sh -a -s '-screen 0 1600x1000x24' sh -c '
        set -eu
        run=$3
        left=$((146 * $4 / 100))
        top=$(((32 + 36) * $4 / 100))
        width=$((754 * $4 / 100))
        height=$((478 * $4 / 100))
        tableTop=$(((32 + 36 + 168) * $4 / 100))
        tableHeight=$(((478 - 168) * $4 / 100))
        "$1" "$2" > "$run/output" 2> "$run/error" &
        process=$!
        owner=
        finish() {
            if [ -n "$owner" ]; then kill "$owner" 2>/dev/null || :; wait "$owner" 2>/dev/null || :; fi
            kill "$process" 2>/dev/null || :
            wait "$process" 2>/dev/null || :
        }
        trap finish EXIT
        window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila · Закупки$")
        capture() {
            import -window "$window" "$run/live.png"
            magick "$run/live.png" -depth 8 rgba:- > "$run/full.rgba"
            magick "$run/live.png" -crop "${width}x${height}+${left}+${top}" +repage -depth 8 rgba:- > "$run/body.rgba"
            magick "$run/live.png" -crop "${width}x${tableHeight}+${left}+${tableTop}" +repage -depth 8 rgba:- > "$run/lines.rgba"
        }
        await_frame() {
            kind=$1
            expected=$2
            equal=$3
            attempt=0
            while [ "$attempt" -lt 50 ]; do
                capture
                match=0
                if cmp -s "$run/$expected.rgba" "$run/$kind.rgba"; then match=1; fi
                if [ "$match" -eq "$equal" ]; then return; fi
                attempt=$((attempt + 1))
                sleep .1
            done
            printf "Invoice %s frame failed at %s (equal=%s)\n" "$kind" "$expected" "$equal" >&2
            exit 1
        }
        keep() {
            cp "$run/$1.rgba" "$run/$2.rgba"
        }
        clipboard() {
            if [ -n "$owner" ]; then kill "$owner" 2>/dev/null || :; wait "$owner" 2>/dev/null || :; fi
            python3 native/check-gui-clipboard.py --own "$1" > "$run/clipboard.out" 2> "$run/clipboard.err" &
            owner=$!
            attempt=0
            until grep -Fxq READY "$run/clipboard.out"; do
                attempt=$((attempt + 1))
                [ "$attempt" -lt 40 ] || { cat "$run/clipboard.err" >&2; exit 1; }
                sleep .1
            done
        }
        await_frame full start 1
        xdotool windowfocus --sync "$window"
        xdotool key Home
        await_frame full start 0
        keep full group
        xdotool key Down
        await_frame full group 0
        keep full journal
        keep body journal-body
        xdotool key Return
        await_frame full journal 0
        keep lines initial
        xdotool key Insert
        await_frame lines initial 0
        keep lines added

        xdotool key --delay 180 Return ctrl+a
        xdotool type --delay 80 102
        xdotool key Return
        await_frame lines added 0
        keep lines product

        xdotool key --delay 180 Right Return ctrl+a
        xdotool type --delay 80 3
        xdotool key Return
        await_frame lines product 0
        keep lines quantity

        xdotool key --delay 180 Right Return ctrl+a
        xdotool type --delay 80 12,34
        xdotool key Return
        await_frame lines quantity 0
        keep lines price

        xdotool key --delay 180 Home Left Left
        await_frame lines price 0
        keep lines before-paste
        clipboard "$(printf "103\t2\t7,50\n104\t4\t10,10")"
        xdotool key ctrl+v
        await_frame lines before-paste 0
        keep lines pasted
        xdotool key ctrl+d
        await_frame lines pasted 0
        keep lines duplicate
        xdotool key alt+Up
        await_frame lines duplicate 0
        keep lines moved
        xdotool key Delete
        await_frame lines moved 0
        keep lines removed

        xdotool key Home
        sleep .3
        capture
        keep full before-bad-paste
        keep lines before-bad-lines
        clipboard "$(printf "101\t9\t1,01\n999\t3\t2,20")"
        xdotool key ctrl+v
        await_frame full before-bad-paste 0
        await_frame lines before-bad-lines 1
        keep full bad-paste

        xdotool key --delay 180 Return ctrl+a
        xdotool type --delay 80 999
        sleep .3
        capture
        keep full before-reject
        xdotool key Return
        await_frame full before-reject 0
        await_frame lines before-bad-lines 1
        xdotool key --delay 230 Escape Escape
        await_frame body journal-body 1

        xdotool key --delay 200 Down Return Escape Up Return
        await_frame lines before-bad-lines 1
        xdotool key --delay 220 Escape Escape Tab Tab Return
        wait "$process"
        trap - EXIT
        finish
    ' sh "$program" "--window$suffix" "$run" "$scale"; then
        cat "$run/error" "$run/output" >&2
        exit 1
    fi
    [ ! -s "$run/error" ]
    grep -Fxq 'JOURNAL CLOSED' "$run/output"
    printf 'PASS invoice lines %s%%: cell edits, row actions, atomic TSV and retained draft\n' "$scale"
done
