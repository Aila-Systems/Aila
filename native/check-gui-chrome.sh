#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run xdotool import identify magick timeout
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path packages/gui/aila.toml

for scale in 100 150; do
    mode=--chrome-window
    png=--chrome-png
    width=480
    height=240
    click_x=460
    click_y=16
    if [ "$scale" = 150 ]; then
        mode=--chrome-window-150
        png=--chrome-png-150
        width=720
        height=360
        click_x=690
        click_y=24
    fi
    rm -f -- "$work/headless.png"
    packages/gui/target/debug/gui "$work/headless.png" "$png"
    [ "$(identify -format '%wx%h' "$work/headless.png")" = "${width}x${height}" ]
    env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
        timeout 20s xvfb-run -a -s '-screen 0 1920x1080x24' sh -c '
        set -eu
        packages/gui/target/debug/gui "$2" > "$1/window.out" 2> "$1/window.err" &
        process=$!
        trap '\''kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'\'' EXIT
        window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila chrome$")
        sleep 0.3
        import -window "$window" "$1/live.png"
        xdotool windowfocus "$window" mousemove --window "$window" "$3" "$4" click 1
        wait "$process"
        trap - EXIT
    ' sh "$work" "$mode" "$click_x" "$click_y"
    [ ! -s "$work/window.err" ]
    printf 'CHROME FRAME PASS\nCHROME CLOSED\n' > "$work/window.expected"
    cmp -s "$work/window.expected" "$work/window.out"
    [ "$(identify -format '%wx%h' "$work/live.png")" = "${width}x${height}" ]
    magick "$work/headless.png" -depth 8 rgba:- > "$work/headless.rgba"
    magick "$work/live.png" -depth 8 rgba:- > "$work/live.rgba"
    cmp -s "$work/headless.rgba" "$work/live.rgba"
    printf 'PASS GUI Aila chrome %s%%: headless and X11 pixels, close button\n' "$scale"
done
