#!/bin/sh
set -eu
cd "$(dirname "$0")/../"

if [ "${1:-}" = --x11 ]; then
    program=$2
    work=$3
    shift 3
    export GDK_BACKEND=x11 AILA_GUI_TRACE_PRESENT=1
    "$program" "$@" >"$work/probe.out" 2>"$work/probe.err" &
    app=$!
    trap 'kill "$app" 2>/dev/null || :; wait "$app" 2>/dev/null || :' EXIT
    timeout 12s sh -c 'while [ "$(grep -c "^AILA_GUI_CPU_PRESENT " "$1")" -lt 3 ]; do
        kill -0 "$2" || exit 1
        sleep 0.05
    done' sh "$work/probe.err" "$app"
    window=$(xdotool search --onlyvisible --all --pid "$app" --name '^Aila CPU patch$')
    xdotool windowsize --sync "$window" 276 204
    wait "$app"
    trap - EXIT
    grep -Fx 'CPU PATCH PASS' "$work/probe.out"
    [ "$(grep -c '^AILA_GUI_CPU_PATCH ' "$work/probe.err")" -eq 2 ]
    exit
fi

. native/test-prerequisites.sh
require_example_commands "Aila GUI CPU patch" xdotool timeout xvfb-run dbus-run-session
mkdir -p target/aila-ui-work
work=$(mktemp -d "$PWD/target/aila-ui-work/cpu-patch-check.XXXXXXXX")
printf 'Aila CPU patch evidence %s\n' "$work"
mkdir -p "$work/probe/src"
cp native/fixtures/gui-cpu-patch.aila "$work/probe/src/main.aila"
cat > "$work/probe/aila.toml" <<TOML
[package]
name = "gui-cpu-patch-check"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes", "std/bytes"]
[dependencies]
gui = { path = "$PWD/packages/gui" }
graphics = { path = "$PWD/packages/graphics" }
TOML
native/aila build --manifest-path "$work/probe/aila.toml" --release --target-dir "$work/build"
program="$work/build/release/gui-cpu-patch-check"
for scale in 100 150 native2; do
    mkdir "$work/$scale"
    if [ "$scale" = 100 ]; then
        GDK_SCALE=1 timeout 30s native/xvfb-gui.sh -a sh "$0" --x11 "$program" "$work/$scale"
    elif [ "$scale" = 150 ]; then
        GDK_SCALE=1 timeout 30s native/xvfb-gui.sh -a sh "$0" --x11 "$program" "$work/$scale" --150
    else
        GDK_SCALE=2 timeout 30s native/xvfb-gui.sh -a sh "$0" --x11 "$program" "$work/$scale" --150
    fi
done
