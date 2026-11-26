#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
require_example_commands zip-flat "${CC:-cc}" pkg-config python3
pkg-config --exists libffi zlib || skip_example_check zip-flat 'libffi or zlib development files are missing'
python3 -c 'import ctypes; ctypes.CDLL("libz.so.1")' ||
    skip_example_check zip-flat 'zlib runtime is unavailable'
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang test ${flag:+"$flag"} --manifest-path examples/zip-flat/ailang.toml --target-dir "$work/build"
    native/ailang build ${flag:+"$flag"} --manifest-path examples/zip-flat/ailang.toml --target-dir "$work/build"
    python3 examples/zip-flat/check.py "$work/build/$profile/zip-flat"
done
