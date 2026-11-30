#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
require_example_network HTTP
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
sh examples/http/build.sh "$work/http-probe"
native/aila test --manifest-path examples/http/aila.toml
unshare --user --map-root-user --net python3 -B tests/native/http_probe.py "$work"
