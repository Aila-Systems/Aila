#!/bin/sh
set -eu
if [ "$#" -lt 2 ]; then
    printf '%s\n' 'usage: sh native/with-aarch64-emulation.sh QEMU_AARCH64 COMMAND [ARG...]' >&2
    exit 2
fi
runner=$(realpath -e -- "$(command -v "$1")")
shift
mountpoint=$(mktemp -d)
trap 'rmdir -- "$mountpoint"' EXIT
unshare --user --map-root-user --mount --propagation private -- sh -eu -c '
    mount -t binfmt_misc binfmt_misc "$1"
    python3 - "$1" "$2" <<'"'"'PY'"'"'
import sys
from pathlib import Path

mountpoint = Path(sys.argv[1])
if {entry.name for entry in mountpoint.iterdir()} != {"register", "status"}:
    raise SystemExit("expected an empty binfmt_misc registry in the private namespace")

def escapes(payload):
    return "".join(f"\\x{byte:02x}" for byte in payload)

magic = b"\x7fELF\x02\x01\x01" + b"\0" * 11 + b"\xb7\x00"
mask = b"\xff" * 7 + b"\0" * 11 + b"\xff" * 2
entry = f":ailang-arm64:M::{escapes(magic)}:{escapes(mask)}:{sys.argv[2]}:F"
(mountpoint / "register").write_text(entry)
PY
    shift 2
    exec "$@"
' sh "$mountpoint" "$runner" "$@"
