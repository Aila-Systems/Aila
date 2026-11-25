#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
sh examples/tunnel/build.sh "$work/ail-tunnel"
sh examples/http/build.sh "$work/http-probe"
unshare --user --map-root-user --net python3 -B tests/native/tunnel.py "$work"
