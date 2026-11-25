#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
mode=${1:-loopback}
case "$mode" in
    loopback|audit) wg='' ;;
    wireguard|native-control|controller-ipc|config) wg=$(realpath "$(command -v "${WG:-wg}")") ;;
    *) printf '%s\n' 'usage: check-probe.sh [loopback|wireguard|native-control|controller-ipc|config|audit]' >&2; exit 2 ;;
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
elif [ "$mode" = controller-ipc ] || [ "$mode" = config ]; then
    build controller native/netlink.ail native/rtnetlink.ail native/wireguard.ail \
        examples/vpn/control-protocol.ail examples/vpn/controller.ail
    if [ "$mode" = controller-ipc ]; then
        build controller-client native/netlink.ail native/rtnetlink.ail \
            examples/vpn/control-protocol.ail tests/native/controller_client.ail
    else
        build configuration examples/vpn/control-protocol.ail examples/vpn/config.ail tests/native/vpn_config.ail
    fi
elif [ "$mode" = audit ]; then
    build audit native/system.ail examples/vpn/control-protocol.ail examples/vpn/text.ail \
        examples/vpn/audit.ail tests/native/vpn_audit.ail
fi

unshare --user --map-root-user --net python3 tests/native/vpn_probe.py "$mode" "$work" "$wg"
