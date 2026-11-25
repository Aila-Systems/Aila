#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
mode=${1:-loopback}
case "$mode" in
    loopback) wg='' ;;
    wireguard|native-control|controller-ipc) wg=$(realpath "$(command -v "${WG:-wg}")") ;;
    *) printf '%s\n' 'usage: check-probe.sh [loopback|wireguard|native-control|controller-ipc]' >&2; exit 2 ;;
esac

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cp "${AILANGC:-target/native/ailangc}" "$work/ailangc"
build() {
    output=$1
    shift
    cat native/files.ail native/sockets.ail "$@" > "$work/$output.ail"
    bwrap --unshare-all --die-with-parent --clearenv --bind "$work" / --chdir / \
        /ailangc "/$output.ail" -o "/$output"
}
build probe examples/vpn/probe.ail

if [ "$mode" = native-control ]; then
    build control native/netlink.ail native/rtnetlink.ail native/wireguard.ail tests/native/wireguard.ail
elif [ "$mode" = controller-ipc ]; then
    build controller native/netlink.ail native/rtnetlink.ail native/wireguard.ail \
        examples/vpn/control-protocol.ail examples/vpn/controller.ail
    build controller-client native/netlink.ail native/rtnetlink.ail \
        examples/vpn/control-protocol.ail tests/native/controller_client.ail
fi

unshare --user --map-root-user --net python3 tests/native/vpn_probe.py "$mode" "$work" "$wg"
