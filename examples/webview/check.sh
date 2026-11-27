#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
require_example_commands WebView "${CC:-cc}" pkg-config
pkg-config --exists libffi || skip_example_check WebView 'libffi development files are missing'
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
manifest=examples/webview/ailang.toml
for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang test ${flag:+"$flag"} --manifest-path "$manifest" --target-dir "$work/build"
    native/ailang build ${flag:+"$flag"} --manifest-path "$manifest" --target-dir "$work/build"
done
require_example_commands WebView Xvfb xvfb-run xdotool python3
if ! python3 -c 'import ctypes; library = ctypes.CDLL("libwebkit2gtk-4.1.so.0"); library.webkit_user_content_manager_register_script_message_handler_with_reply' >/dev/null 2>&1; then
    skip_example_check WebView 'WebKitGTK 4.1 runtime version 2.40 or later is missing'
fi

printf '%s\n' \
    '{"value":0,"revision":1,"status":"out-of-range"}' \
    '{"value":1,"revision":2,"status":"applied"}' \
    '{"value":0,"revision":3,"status":"applied"}' > "$work/expected"

for profile in debug release; do
    app="$work/build/$profile/webview"
    status=0
    env -u DISPLAY -u WAYLAND_DISPLAY GDK_BACKEND=x11 "$app" examples/webview/web/index.html \
        > "$work/no-display.out" 2> "$work/no-display.err" || status=$?
    [ "$status" -eq 2 ]
    [ ! -s "$work/no-display.out" ]
    grep -Fxq 'WebView could not open a display' "$work/no-display.err"

    timeout 50s xvfb-run -a sh -c '
        set -eu
        export GDK_BACKEND=x11
        process=
        trap '"'"'if [ -n "$process" ]; then kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :; fi'"'"' EXIT
        title() { timeout 10s xdotool search --sync --onlyvisible --name "^$1$" 2> /dev/null; }
        "$1" examples/webview/web/index.html --trace > "$2/live.ailtr" 2> "$2/live.err" &
        process=$!
        window=$(title "AILang WebView 0 v1 snapshot")
        xdotool windowfocus "$window" key minus
        title "AILang WebView 0 v1 out-of-range" > /dev/null
        xdotool mousemove --window "$window" 322 254 click 1
        title "AILang WebView 1 v2 applied" > /dev/null
        xdotool key minus
        title "AILang WebView 0 v3 applied" > /dev/null
        xdotool key Escape
        wait "$process"
        process=

        "$1" examples/webview/tests/bridge.html > "$2/bridge.out" 2> "$2/bridge.err" &
        process=$!
        window=$(title "WebView bridge validated and local document retained")
        xdotool windowfocus "$window" key Escape
        wait "$process"
        process=
    ' sh "$app" "$work" || {
        cat "$work/live.err" "$work/bridge.err" 2>/dev/null || :
        exit 1
    }
    grep -Fxq 'StateProperty: counterStaysInRange' "$work/live.err"
    [ ! -s "$work/bridge.out" ]
    native/ailang run examples/webview/replay.ail "$work/live.ailtr" --explain \
        > "$work/$profile.out" 2> "$work/$profile.report"
    cmp "$work/expected" "$work/$profile.out"
    grep -Fxq 'StateProperty: counterStaysInRange' "$work/$profile.report"
    [ "$(grep -c '^AILOBS' "$work/$profile.report")" -eq 3 ]
done
cmp "$work/debug.report" "$work/release.report"
printf '%s\n' 'PASS WebView: HTML/JS, AILang properties, bridge validation, CSP and native trace replay in debug and release'
