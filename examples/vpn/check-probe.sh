#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
mode=${1:-loopback}
case "$mode" in
    loopback) wg='' ;;
    wireguard) wg=$(realpath "$(command -v "${WG:-wg}")") ;;
    *) printf '%s\n' 'usage: check-probe.sh [loopback|wireguard]' >&2; exit 2 ;;
esac

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cp "${AILANGC:-target/native/ailangc}" "$work/ailangc"
cat native/files.ail native/sockets.ail examples/vpn/probe.ail > "$work/probe.ail"
bwrap --unshare-all --die-with-parent --clearenv --bind "$work" / --chdir / \
    /ailangc /probe.ail -o /probe

unshare --user --map-root-user --net python3 tests/native/vpn_probe.py "$mode" "$work" "$wg"
