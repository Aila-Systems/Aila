#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
require_example_commands https-download "${CC:-cc}" openssl python3
require_example_pkg_config https-download libffi openssl
openssl req -help 2>&1 | grep -q -- '-not_before' ||
    skip_example_check https-download 'openssl req lacks fixed-date certificate options'
python3 -c 'import ctypes, ssl; ctypes.CDLL("libcurl.so.4"); ctypes.CDLL("libssl.so.3"); ctypes.CDLL("libcrypto.so.3")' 2>/dev/null ||
    skip_example_check https-download 'libcurl, OpenSSL 3 or Python SSL runtime is unavailable'
require_example_loopback https-download
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

for profile in debug release; do
    record_example_profile "$profile" START
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path examples/https-download/ailang.toml --target-dir "$work/build"
    python3 examples/https-download/check.py "$work/build/$profile/https-download" "$work/$profile"
    record_example_profile "$profile" PASS
done
