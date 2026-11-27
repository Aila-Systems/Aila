#!/bin/sh
set -eu
project=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
exec sh "$project/stdlib/native/link-macos.sh" "$@"
