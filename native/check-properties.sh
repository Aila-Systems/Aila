#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
export AILAC
AILAC=$(realpath "${1:-target/native/ailac}")
exec python3 -B tests/native/properties.py
