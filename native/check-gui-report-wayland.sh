#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI spectacle identify magick timeout
[ -n "${WAYLAND_DISPLAY:-}" ] || { echo 'Wayland display required' >&2; exit 1; }
mkdir -p target
work=$(mktemp -d "$PWD/target/check-gui-report-wayland.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path examples/gui-report/aila.toml --target-dir "$work/build"
program="$work/build/debug/gui-report"
export program

for scale in 200 300; do
    window_mode=--window
    size=800x600
    if [ "$scale" = 300 ]; then
        window_mode=--window-150
        size=1200x900
    fi
    expected="$work/expected.png"
    actual="$work/actual.png"
    rm -f -- "$expected" "$actual"
    "$program" "--png-$scale" "$expected" \
        > "$work/headless.out" 2> "$work/headless.err"
    [ ! -s "$work/headless.err" ]
    grep -Fxq 'REPORT PNG PASS' "$work/headless.out"
    env -u DISPLAY GDK_BACKEND=wayland GDK_SCALE=2 timeout 30s sh -c '
        set -eu
        "$program" "$1" > "$3" 2> "$4" &
        process=$!
        trap '\''kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'\'' EXIT
        sleep 2
        kill -0 "$process"
        spectacle --activewindow --background --nonotify --output "$2" >/dev/null
    ' sh "$window_mode" "$actual" "$work/window.out" "$work/window.err"
    [ ! -s "$work/window.err" ]
    [ "$(identify -format '%wx%h' "$expected")" = "$size" ]
    actual_size=$(identify -format '%wx%h' "$actual")
    [ "$actual_size" = "$size" ] || {
        echo "Wayland screenshot is $actual_size; expected $size without decorations" >&2
        exit 1
    }
    magick "$expected" -depth 8 rgba:- > "$work/expected.rgba"
    magick "$actual" -depth 8 rgba:- > "$work/actual.rgba"
    cmp -s "$work/expected.rgba" "$work/actual.rgba" || {
        echo 'Wayland screenshot pixels differ from the headless frame' >&2
        exit 1
    }
    printf 'PASS GUI report Wayland native 2x with %s%% app zoom: %s pixel parity\n' \
        "$((scale / 2))" "$size"
done
