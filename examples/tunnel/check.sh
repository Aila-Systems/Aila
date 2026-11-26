#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
require_example_network AILT
require_example_commands AILT nsenter ping
if [ ! -c /dev/net/tun ]; then skip_example_check AILT '/dev/net/tun is missing'; fi
if ! unshare --user --map-root-user --net sh -ec '
    ip tuntap add dev ailang-check mode tun
    unshare --net true
' >/dev/null 2>&1; then
    skip_example_check AILT 'TUN or nested network namespaces are unavailable'
fi
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
sh examples/tunnel/build.sh "$work/ail-tunnel"
sh examples/http/build.sh "$work/http-probe"
native/ailang test --manifest-path examples/tunnel/ailang.toml
unshare --user --map-root-user --net python3 -B tests/native/tunnel.py "$work"
