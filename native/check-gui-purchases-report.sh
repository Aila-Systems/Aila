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
    mode=--window
    if [ "$scale" = 150 ]; then mode=--window-150; fi
    if ! env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 \
        timeout 65s native/xvfb-gui.sh -a -s '-screen 0 1600x1000x24' sh -s -- \
        "$program" "$mode" "$run" "$scale" <<'SH'
set -eu
run=$3
scale=$4
left=$((146 * scale / 100))
body_top=$(((32 + 36) * scale / 100))
preview_top=$(((32 + 64) * scale / 100))
width=$((754 * scale / 100))
body_height=$((298 * scale / 100))
preview_height=$((270 * scale / 100))
window_width=$((900 * scale / 100))
window_height=$(((32 + 360) * scale / 100))

xdotool mousemove 1540 920
"$1" "$2" > "$run/output" 2> "$run/error" &
process=$!
cleanup() { kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :; }
trap cleanup EXIT
window=$(timeout 8s xdotool search --sync --onlyvisible --name '^Aila · Закупки$')
xdotool windowfocus --sync "$window"
xdotool windowsize --sync "$window" "$window_width" "$window_height"

capture() {
    import -window "$window" "$run/window.png"
    magick "$run/window.png" -crop "$width"x"$2"+"$left"+"$1" +repage -depth 8 rgba:- > "$run/area.rgba"
}

await_frame() {
    for attempt in $(seq 1 50); do
        capture "$1" "$2"
        if cmp -s "$3" "$run/area.rgba"; then
            if [ "$4" = equal ]; then return; fi
        elif [ "$4" = different ]; then return
        fi
        sleep .1
    done
    printf 'Report frame did not become %s at y=%s (%s)\n' "$4" "$1" "$3" >&2
    return 1
}

click_at() {
    xdotool mousemove --window "$window" "$(($1 * scale / 100))" "$(((32 + $2) * scale / 100))" click 1
    xdotool mousemove --window "$window" "$((800 * scale / 100))" "$(((32 + 125) * scale / 100))"
}

for attempt in $(seq 1 50); do
    capture "$body_top" "$body_height"
    dimensions=$(magick identify -format '%wx%h' "$run/window.png")
    colors=$(magick identify -format '%k' "$run/window.png")
    if [ "$dimensions" = "$window_width"x"$window_height" ] && [ "$colors" -gt 10 ]; then break; fi
    sleep .1
done
[ "$dimensions" = "$window_width"x"$window_height" ] && [ "$colors" -gt 10 ]
cp "$run/area.rgba" "$run/journal.rgba"

click_at 40 50
await_frame "$body_top" "$body_height" "$run/journal.rgba" different
capture "$preview_top" "$preview_height"
cp "$run/area.rgba" "$run/all.rgba"
xdotool key F2
await_frame "$preview_top" "$preview_height" "$run/all.rgba" different
cp "$run/area.rgba" "$run/supplier.rgba"
click_at 520 50
await_frame "$preview_top" "$preview_height" "$run/supplier.rgba" different
cp "$run/area.rgba" "$run/no-total.rgba"

xdotool key equal
await_frame "$preview_top" "$preview_height" "$run/no-total.rgba" different
cp "$run/area.rgba" "$run/zoom.rgba"
xdotool key Down
await_frame "$preview_top" "$preview_height" "$run/zoom.rgba" different
capture "$body_top" "$body_height"
cp "$run/area.rgba" "$run/report-state.rgba"
xdotool key ctrl+Tab
await_frame "$body_top" "$body_height" "$run/report-state.rgba" different
xdotool key ctrl+Tab
await_frame "$body_top" "$body_height" "$run/report-state.rgba" equal
xdotool key ctrl+w
await_frame "$body_top" "$body_height" "$run/report-state.rgba" different
click_at 40 50
await_frame "$body_top" "$body_height" "$run/report-state.rgba" equal

xdotool key Up
await_frame "$preview_top" "$preview_height" "$run/zoom.rgba" equal
xdotool key --delay 220 Escape Escape
wait "$process"
trap - EXIT
[ ! -s "$run/error" ]
grep -Fxq 'JOURNAL CLOSED' "$run/output"
SH
    then
        cat "$run/error" "$run/output" >&2 2>/dev/null || :
        exit 1
    fi
    printf 'PASS purchases report %s%%: filtering, totals, zoom and scroll survive reopening\n' "$scale"
done
