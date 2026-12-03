#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
printf '%s\n' sample > "$work/file"

check() {
    "$@" > "$work/actual"
    test "$(cat "$work/actual")" = A
}

for profile in debug release; do
    set --
    if [ "$profile" = release ]; then set -- --release; fi
    "$compiler" "$@" tests/native/tun_socket.aila -o "$work/tun-socket"
    (cd "$work"; check ./tun-socket)
    printf '%s\n' "$profile: mixed file/socket poll and invalid TUN request PASS"
    if ! command -v bwrap >/dev/null || [ ! -c /dev/net/tun ]; then
        printf '%s\n' "$profile: TUN creation and ioctl failure NOT_RUN (no isolated TUN fixture)"
        continue
    fi
    set -- bwrap --unshare-user --unshare-net --uid 0 --gid 0 --cap-add CAP_NET_ADMIN --ro-bind / / --proc /proc
    if ! "$@" -- /bin/true >/dev/null 2>&1; then
        printf '%s\n' "$profile: TUN creation and ioctl failure NOT_RUN (network namespace unavailable)"
        continue
    fi
    check "$@" --dev-bind /dev/net/tun /dev/net/tun --chdir "$work" -- ./tun-socket open
    (ulimit -n 64; check "$@" --dev-bind /dev/null /dev/net/tun --chdir "$work" -- ./tun-socket ioctl-fd)
    printf '%s\n' "$profile: exclusive TUN reopen and cleanup after 256 failed ioctls PASS"
done

for name in tunOpen tunOpenOwned waitFileAndSocket; do
    printf 'import { %s } from "std/os/linux"; write(65);\n' "$name" > "$work/import.aila"
    status=0
    "$compiler" --safe --check "$work/import.aila" > "$work/actual" 2> "$work/error" || status=$?
    test "$status" = 2
    test ! -s "$work/actual"
    case "$name" in
        waitFileAndSocket) grep -Fq 'SAFE003' "$work/error" ;;
        *) grep -Fq 'SAFE002' "$work/error" ;;
    esac
done
printf '%s\n' 'Raw TUN exports and the trusted socket adapter retain their safe-mode diagnostics PASS'
