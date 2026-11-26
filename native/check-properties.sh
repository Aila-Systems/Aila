#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
export AILANGC
AILANGC=$(realpath "${1:-target/native/ailangc}")
exec python3 -B tests/native/properties.py
