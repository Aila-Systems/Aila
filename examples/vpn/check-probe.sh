#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
mode=${1:-loopback}
case "$mode" in
    loopback) wg='' ;;
    wireguard|native-control) wg=$(realpath "$(command -v "${WG:-wg}")") ;;
    *) printf '%s\n' 'usage: check-probe.sh [loopback|wireguard|native-control]' >&2; exit 2 ;;
esac

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cp "${AILANGC:-target/native/ailangc}" "$work/ailangc"
cat native/files.ail native/sockets.ail examples/vpn/probe.ail > "$work/probe.ail"
bwrap --unshare-all --die-with-parent --clearenv --bind "$work" / --chdir / \
    /ailangc /probe.ail -o /probe

if [ "$mode" = native-control ]; then
    cat native/files.ail native/sockets.ail native/netlink.ail native/rtnetlink.ail \
        native/wireguard.ail tests/native/wireguard.ail > "$work/control.ail"
    bwrap --unshare-all --die-with-parent --clearenv --bind "$work" / --chdir / \
        /ailangc /control.ail -o /control
fi

unshare --user --map-root-user --net python3 tests/native/vpn_probe.py "$mode" "$work" "$wg"
