#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
require_example_commands gzip-stream "${CC:-cc}" pkg-config python3
pkg-config --exists libffi zlib libcrypto || skip_example_check gzip-stream 'libffi, zlib or OpenSSL development files are missing'
python3 -c 'import ctypes; ctypes.CDLL("libz.so.1"); ctypes.CDLL("libcrypto.so.3")' ||
    skip_example_check gzip-stream 'zlib or OpenSSL 3 runtime is unavailable'
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang test ${flag:+"$flag"} --manifest-path examples/gzip-stream/ailang.toml --target-dir "$work/build"
    native/ailang build ${flag:+"$flag"} --manifest-path examples/gzip-stream/ailang.toml --target-dir "$work/build"
    python3 examples/gzip-stream/check.py "$work/build/$profile/gzip-stream"
done
