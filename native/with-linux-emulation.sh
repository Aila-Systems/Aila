#!/bin/sh
set -eu
architecture=${1:-}
case "$architecture" in
    aarch64|riscv64) shift ;;
    *) printf '%s\n' 'usage: sh native/with-linux-emulation.sh aarch64|riscv64 QEMU COMMAND [ARG...]' >&2; exit 2 ;;
esac
if [ "$#" -lt 2 ]; then
    printf '%s\n' 'usage: sh native/with-linux-emulation.sh aarch64|riscv64 QEMU COMMAND [ARG...]' >&2
    exit 2
fi
runner=$(realpath -e -- "$(command -v "$1")")
shift
mountpoint=$(mktemp -d)
trap 'rmdir -- "$mountpoint"' EXIT
unshare --user --map-root-user --mount --propagation private -- sh -eu -c '
    mount -t binfmt_misc binfmt_misc "$1"
    python3 - "$1" "$2" "$3" <<'"'"'PY'"'"'
import sys
from pathlib import Path

mountpoint = Path(sys.argv[1])
if {entry.name for entry in mountpoint.iterdir()} != {"register", "status"}:
    raise SystemExit("expected an empty binfmt_misc registry in the private namespace")

def escapes(payload):
    return "".join(f"\\x{byte:02x}" for byte in payload)

architecture = sys.argv[3]
machine = {"aarch64": b"\xb7\x00", "riscv64": b"\xf3\x00"}[architecture]
magic = b"\x7fELF\x02\x01\x01" + b"\0" * 11 + machine
mask = b"\xff" * 7 + b"\0" * 11 + b"\xff" * 2
entry = f":ailang-{architecture}:M::{escapes(magic)}:{escapes(mask)}:{sys.argv[2]}:F"
(mountpoint / "register").write_text(entry)
PY
    shift 3
    exec "$@"
' sh "$mountpoint" "$runner" "$architecture" "$@"
