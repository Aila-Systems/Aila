#!/bin/sh
set -eu

for dependency in dbus-run-session xvfb-run; do
    if ! command -v "$dependency" >/dev/null 2>&1; then
        printf 'SKIP virtual GUI (missing %s)\n' "$dependency" >&2
        exit 77
    fi
done

runtime=$(mktemp -d)
trap 'rm -rf -- "$runtime"' EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
unset DISPLAY WAYLAND_DISPLAY WAYLAND_SOCKET DBUS_SESSION_BUS_ADDRESS IBUS_ADDRESS AT_SPI_BUS_ADDRESS
export XDG_RUNTIME_DIR="$runtime" GTK_USE_PORTAL=0 NO_AT_BRIDGE=1
dbus-run-session --config-file="$(dirname "$0")/gui-test-bus.conf" -- xvfb-run "$@"
