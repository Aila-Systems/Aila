#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI timeout
[ -n "${DISPLAY:-}" ] || { echo 'X11 display required' >&2; exit 1; }
mkdir -p target
work=$(mktemp -d "$PWD/target/check-gui-pixel-window-live.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
native/aila build --manifest-path packages/gui/aila.toml --target-dir "$work/build"
program="$work/build/debug/gui"
env -u WAYLAND_DISPLAY GDK_BACKEND=x11 \
    timeout 20s "$program" --pixel-window-state-probe \
    > "$work/state.out" 2> "$work/state.err"
[ ! -s "$work/state.err" ]
printf 'MAXIMIZED\nRESTORED\nMINIMIZED\nVISIBLE\n' > "$work/state.expected"
cmp -s "$work/state.expected" "$work/state.out"
printf 'PASS GUI live X11 window actions: maximize, restore, minimize, show\n'
