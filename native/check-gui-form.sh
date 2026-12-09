#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI xvfb-run dbus-run-session xdotool import identify magick timeout
mkdir -p target
work=$(mktemp -d "$PWD/target/check-gui-form.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path examples/gui-form/aila.toml --target-dir "$work/build"
program="$work/build/debug/gui-form"

for scale in 100 150; do
    directory="$work/$scale"
    mkdir "$directory"
    suffix=
    if [ "$scale" = 150 ]; then suffix=-150; fi
    "$program" "$directory/wide.png" "--form-wide$suffix"
    "$program" "$directory/narrow.png" "--form-narrow$suffix"
    for form in wide narrow; do
        magick "$directory/$form.png" -depth 8 rgba:- > "$directory/$form.rgba"
    done
    width=$((400 * scale / 100))
    height=$((360 * scale / 100))
    [ "$(identify -format '%wx%h' "$directory/wide.png")" = "$((width * 2))x$height" ]
    [ "$(identify -format '%wx%h' "$directory/narrow.png")" = "${width}x$height" ]
    env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
        timeout 35s native/xvfb-gui.sh -a -s '-screen 0 1600x1000x24' sh -c '
        set -eu
        directory=$1
        "$2" "$3" > "$directory/output" 2> "$directory/error" &
        process=$!
        trap '\''kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'\'' EXIT
        window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila form$")
        wait_frame() {
            form=$1
            attempts=0
            while [ "$attempts" -lt 40 ]; do
                import -window "$window" "$directory/live.png"
                magick "$directory/live.png" -depth 8 rgba:- > "$directory/live.rgba"
                if cmp -s "$directory/$form.rgba" "$directory/live.rgba"; then return; fi
                attempts=$((attempts + 1))
                sleep 0.1
            done
            echo "Form window did not match headless $form frame" >&2
            cat "$directory/error" >&2
            exit 1
        }
        wait_frame wide
        xdotool windowsize "$window" "$4" "$5"
        wait_frame narrow
        xdotool windowfocus "$window" key Tab
        x=$((50 * $6 / 100))
        y=$((60 * $6 / 100))
        attempts=0
        while :; do
            import -window "$window" "$directory/focused.png"
            border=$(magick "$directory/focused.png" -format "%[pixel:p{$x,$y}]" info:)
            if [ "$border" = "srgb(32,111,183)" ]; then break; fi
            attempts=$((attempts + 1))
            if [ "$attempts" -ge 40 ]; then
                echo "Save focus did not appear at $x,$y, last pixel: $border" >&2
                exit 1
            fi
            sleep 0.1
        done
        xdotool windowfocus "$window" key Return Escape
        wait "$process"
        trap - EXIT
    ' sh "$directory" "$program" "--form-window$suffix" "$width" "$height" "$scale"
    [ ! -s "$directory/error" ]
    grep -Fxq 'SAVE' "$directory/output"
    grep -Fxq 'FORM CLOSED' "$directory/output"
    printf 'PASS GUI form %s%%: headless and X11 pixels before and after resize, Tab, Save\n' "$scale"
done
