#!/bin/sh
set -eu
if [ "$#" -lt 2 ]; then
    printf '%s\n' 'usage: sh native/with-aarch64-emulation.sh QEMU_AARCH64 COMMAND [ARG...]' >&2
    exit 2
fi
exec sh "$(dirname "$0")/with-linux-emulation.sh" aarch64 "$@"
