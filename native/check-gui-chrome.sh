#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run dbus-run-session xdotool import identify magick timeout
mkdir -p target
work=$(mktemp -d "$PWD/target/check-gui-chrome.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path packages/gui/aila.toml --target-dir "$work/build"
program="$work/build/debug/gui"
export program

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
    "$program" "$work/headless.png" "$png"
    [ "$(identify -format '%wx%h' "$work/headless.png")" = "${width}x${height}" ]
    env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
        timeout 20s native/xvfb-gui.sh -a -s '-screen 0 1920x1080x24' sh -c '
        set -eu
        "$program" "$2" > "$1/window.out" 2> "$1/window.err" &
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

    resized_width=640
    resized_height=360
    resized_close_x=620
    resized_close_y=16
    if [ "$scale" = 150 ]; then
        resized_width=901
        resized_height=541
        resized_close_x=850
        resized_close_y=24
    fi
    env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
        timeout 20s native/xvfb-gui.sh -a -s '-screen 0 1920x1080x24' sh -c '
        set -eu
        "$program" "$2" > "$1/resize.out" 2> "$1/resize.err" &
        process=$!
        trap '\''kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'\'' EXIT
        window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila chrome$")
        xdotool windowsize "$window" "$3" "$4"
        sleep 0.4
        import -window "$window" "$1/resized.png"
        xdotool windowfocus "$window" mousemove --window "$window" "$5" "$6" click 1
        wait "$process"
        trap - EXIT
    ' sh "$work" "$mode" "$resized_width" "$resized_height" \
        "$resized_close_x" "$resized_close_y"
    [ ! -s "$work/resize.err" ]
    printf 'CHROME FRAME PASS\nCHROME RESIZED\nCHROME CLOSED\n' > "$work/resize.expected"
    cmp -s "$work/resize.expected" "$work/resize.out"
    [ "$(identify -format '%wx%h' "$work/resized.png")" = "${resized_width}x${resized_height}" ]
    edge_x=$((resized_width - 2))
    edge_y=$((resized_height - 2))
    [ "$(magick "$work/resized.png" -format "%[pixel:p{${edge_x},${edge_y}}]" info:)" = 'srgb(238,243,239)' ]
    printf 'PASS GUI Aila chrome %s%%: resized surface, pixel readback, close button\n' "$scale"
done
