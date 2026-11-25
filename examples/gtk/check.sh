#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
sh examples/gtk/build.sh "$work/window"
timeout 15s xvfb-run -a sh -c '
    set -eu
    GDK_BACKEND=x11 "$1/window" > "$1/output" 2> "$1/error" &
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
