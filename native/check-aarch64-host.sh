#!/bin/sh
set -eu
if [ "$#" -gt 2 ]; then
    printf '%s\n' 'usage: sh native/check-aarch64-host.sh [AILAC] QEMU_AARCH64' >&2
    exit 2
fi
exec sh "$(dirname "$0")/check-linux-host.sh" aarch64 "${1:-}" "${2:-${AILA_AARCH64_RUNNER:-}}"
