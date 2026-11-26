#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
require_example_commands GTK "${CC:-cc}" pkg-config
pkg-config --exists libffi || skip_example_check GTK 'libffi development files are missing'
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/gtk"
cp -R examples/gtk/ailang.toml examples/gtk/src examples/gtk/native examples/gtk/tests "$work/gtk/"
native/ailang build --manifest-path "$work/gtk/ailang.toml"
native/ailang test --manifest-path "$work/gtk/ailang.toml"
require_example_commands GTK Xvfb xvfb-run xdotool python3
if ! python3 -c 'import ctypes; ctypes.CDLL("libgtk-3.so.0")' >/dev/null 2>&1; then
    skip_example_check GTK 'GTK 3 runtime is unavailable'
fi
status=0
env -u DISPLAY -u WAYLAND_DISPLAY GDK_BACKEND=x11 "$work/gtk/target/debug/window" \
    > "$work/no-display.out" 2> "$work/no-display.err" || status=$?
[ "$status" = 2 ]
[ ! -s "$work/no-display.out" ]
grep -Fxq 'GTK could not open a display' "$work/no-display.err"
timeout 15s xvfb-run -a sh -c '
    set -eu
    GDK_BACKEND=x11 "$1/gtk/target/debug/window" > "$1/output" 2> "$1/error" &
    process=$!
    trap '"'"'kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'"'"' EXIT
    window=$(timeout 6s xdotool search --sync --onlyvisible --name "^AILang [+] GTK$")
    xdotool windowfocus "$window" key Return
    wait "$process"
    trap - EXIT
' sh "$work"
grep -Fxq 'GTK window closed' "$work/output"
[ ! -s "$work/error" ]
printf '%s\n' 'GTK displayed a window and the Close button ended the native AILang process.'
