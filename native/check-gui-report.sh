#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run dbus-run-session xdotool import identify magick timeout
work=$(mktemp -d)
if [ "${GUI_REPORT_KEEP_WORK:-0}" = 1 ]; then
    printf 'GUI report work: %s\n' "$work"
else
    trap 'rm -rf -- "$work"' EXIT
fi
native/aila build --manifest-path examples/gui-report/aila.toml

for scale in 100 150; do
    png=--png
    page_png=--page-png
    resized_png=--png-resized
    window_mode=--window
    width=400
    height=300
    resized_width=640
    resized_height=360
    page_width=320
    page_height=240
    header_x=280
    header_y=40
    total_x=20
    total_y=196
    if [ "$scale" = 150 ]; then
        png=--png-150
        page_png=--page-png-150
        resized_png=--png-resized-150
        window_mode=--window-150
        width=600
        height=450
        resized_width=901
        resized_height=541
        page_width=480
        page_height=360
        header_x=420
        header_y=60
        total_x=30
        total_y=294
    fi
    rm -f -- "$work/headless.png" "$work/headless-resized.png" "$work/page.png"
    examples/gui-report/target/debug/gui-report "$png" "$work/headless.png" \
        > "$work/headless.out" 2> "$work/headless.err"
    examples/gui-report/target/debug/gui-report "$page_png" "$work/page.png" \
        > "$work/page.out" 2> "$work/page.err"
    examples/gui-report/target/debug/gui-report "$resized_png" "$work/headless-resized.png" \
        > "$work/headless-resized.out" 2> "$work/headless-resized.err"
    [ ! -s "$work/headless.err" ]
    [ ! -s "$work/page.err" ]
    [ ! -s "$work/headless-resized.err" ]
    grep -Fxq 'REPORT PNG PASS' "$work/headless.out"
    grep -Fxq 'REPORT PNG PASS' "$work/page.out"
    grep -Fxq 'REPORT PNG PASS' "$work/headless-resized.out"
    [ "$(identify -format '%wx%h' "$work/headless.png")" = "${width}x${height}" ]
    [ "$(identify -format '%wx%h' "$work/page.png")" = "${page_width}x${page_height}" ]
    [ "$(magick "$work/page.png" -format "%[pixel:p{${header_x},${header_y}}]" info:)" = 'srgba(218,234,248,1)' ]
    [ "$(magick "$work/page.png" -format "%[pixel:p{${total_x},${total_y}}]" info:)" = 'srgba(255,239,190,1)' ]

    env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
        timeout 45s native/xvfb-gui.sh -a -s '-screen 0 1920x1080x24' sh -c '
        set -eu
        examples/gui-report/target/debug/gui-report "$2" > "$1/window.out" 2> "$1/window.err" &
        process=$!
        trap '\''kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'\'' EXIT
        window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila report preview$")
        sleep 0.3
        import -window "$window" "$1/live.png"
        xdotool windowfocus "$window" key Right
        sleep 0.5
        import -window "$window" "$1/second.png"
        xdotool windowfocus "$window" key plus Down
        sleep 0.5
        import -window "$window" "$1/scrolled.png"
        xdotool windowsize "$window" "$3" "$4"
        attempts=0
        while :; do
            import -window "$window" "$1/resized.png"
            actual=$(identify -format "%wx%h" "$1/resized.png")
            if [ "$actual" = "${3}x${4}" ]; then
                edge_x=$(($3 - 2))
                edge_y=$(($4 - 2))
                edge=$(magick "$1/resized.png" -format "%[pixel:p{${edge_x},${edge_y}}]" info:)
                [ "$edge" != "srgb(235,239,244)" ] || break
            fi
            attempts=$((attempts + 1))
            [ "$attempts" -lt 120 ] || exit 1
            sleep 0.25
        done
        xdotool windowfocus "$window" key Escape
        wait "$process"
        trap - EXIT
    ' sh "$work" "$window_mode" "$resized_width" "$resized_height"
    [ ! -s "$work/window.err" ]
    grep -Fxq 'REPORT WINDOW OPEN' "$work/window.out"
    grep -Fxq 'REPORT NEXT PAGE' "$work/window.out"
    grep -Fxq 'REPORT ZOOM IN' "$work/window.out"
    grep -Fxq 'REPORT SCROLL DOWN' "$work/window.out"
    grep -Fxq 'REPORT RESIZED' "$work/window.out"
    grep -Fxq 'REPORT WINDOW CLOSED' "$work/window.out"
    [ "$(identify -format '%wx%h' "$work/live.png")" = "${width}x${height}" ]
    [ "$(identify -format '%wx%h' "$work/resized.png")" = "${resized_width}x${resized_height}" ]
    magick "$work/headless.png" -depth 8 rgba:- > "$work/headless.rgba"
    magick "$work/live.png" -depth 8 rgba:- > "$work/live.rgba"
    magick "$work/second.png" -depth 8 rgba:- > "$work/second.rgba"
    magick "$work/scrolled.png" -depth 8 rgba:- > "$work/scrolled.rgba"
    magick "$work/headless-resized.png" -depth 8 rgba:- > "$work/headless-resized.rgba"
    magick "$work/resized.png" -depth 8 rgba:- > "$work/resized.rgba"
    cmp -s "$work/headless.rgba" "$work/live.rgba"
    ! cmp -s "$work/live.rgba" "$work/second.rgba"
    ! cmp -s "$work/second.rgba" "$work/scrolled.rgba"
    cmp -s "$work/headless-resized.rgba" "$work/resized.rgba"
    edge_x=$((resized_width - 2))
    edge_y=$((resized_height - 2))
    [ "$(magick "$work/resized.png" -format "%[pixel:p{${edge_x},${edge_y}}]" info:)" = 'srgb(235,239,244)' ]
    printf 'PASS GUI report %s%%: headless and X11 pixels, page, zoom, scroll, resize\n' "$scale"
done

# Exercise GTK's native 2x surface scale independently of application zoom.
for hidpi in 200 300; do
    window_mode=--window
    geometry=800x600
    if [ "$hidpi" = 300 ]; then
        window_mode=--window-150
        geometry=1200x900
    fi
    rm -f -- "$work/hidpi-headless.png" "$work/hidpi-live.png"
    examples/gui-report/target/debug/gui-report "--png-$hidpi" "$work/hidpi-headless.png" \
        > "$work/hidpi-headless.out" 2> "$work/hidpi-headless.err"
    [ ! -s "$work/hidpi-headless.err" ]
    grep -Fxq 'REPORT PNG PASS' "$work/hidpi-headless.out"
    magick "$work/hidpi-headless.png" -depth 8 rgba:- > "$work/hidpi-headless.rgba"
    env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=2 \
        timeout 30s native/xvfb-gui.sh -a -s '-screen 0 1920x1080x24' sh -c '
        set -eu
        examples/gui-report/target/debug/gui-report "$2" > "$1/hidpi-window.out" 2> "$1/hidpi-window.err" &
        process=$!
        trap '\''kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'\'' EXIT
        window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila report preview$")
        attempts=0
        while :; do
            import -window "$window" "$1/hidpi-live.png"
            magick "$1/hidpi-live.png" -depth 8 rgba:- > "$1/hidpi-live.rgba"
            if cmp -s "$1/hidpi-headless.rgba" "$1/hidpi-live.rgba"; then break; fi
            attempts=$((attempts + 1))
            [ "$attempts" -lt 40 ] || {
                echo "X11 frame did not match headless output after 40 captures" >&2
                exit 1
            }
            sleep 0.2
        done
        xdotool windowfocus "$window" key Escape
        wait "$process"
        trap - EXIT
    ' sh "$work" "$window_mode"
    [ ! -s "$work/hidpi-window.err" ]
    grep -Fxq 'REPORT WINDOW CLOSED' "$work/hidpi-window.out"
    [ "$(identify -format '%wx%h' "$work/hidpi-headless.png")" = "$geometry" ]
    [ "$(identify -format '%wx%h' "$work/hidpi-live.png")" = "$geometry" ]
    cmp -s "$work/hidpi-headless.rgba" "$work/hidpi-live.rgba"
    printf 'PASS GUI report native 2x with %s%% app zoom: %s pixel parity\n' \
        "$((hidpi / 2))" "$geometry"
done
