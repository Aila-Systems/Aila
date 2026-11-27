#!/bin/sh
set -eu
if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    printf '%s\n' 'usage: sh bootstrap/package-windows-sdk.sh OUTPUT.zip [HOST_AILANGC]' >&2
    exit 2
fi
archive=$(realpath -m -- "$1")
cd "$(dirname "$0")/.."
compiler=$(realpath -e -- "${2:-target/native/ailangc}")
stdlib=$(realpath -e -- "$(dirname "$compiler")/stdlib")
destination=$(dirname -- "$archive")
mkdir -p -- "$destination"
work=$(mktemp -d "$destination/.ailang-windows-sdk.XXXXXX")
trap 'rm -rf -- "$work"' EXIT
suite=$work/sdk
mkdir "$suite"
cp -a -- "$stdlib" "$suite/stdlib"
target=x86_64-pc-windows-msvc

compile() {
    manifest=$1
    tool=$2
    shift 2
    "$compiler" --package --manifest-path "$manifest" --target "$target" "$@" -o "$suite/$tool.exe"
}
compile compiler/ailang.toml ailangc
compile tools/cli/ailang.toml ailang --ffi
compile tools/build/ailang.toml ailang-build --ffi
compile tools/format/ailang.toml ailang-fmt
sh "$stdlib/native/build-ffi.sh" --windows "$stdlib/native/ffi.c" "$suite/libailang-ffi.dll"

mingw=${MINGW_CC:-x86_64-w64-mingw32-gcc}
sysroot=${AILANG_MINGW_SYSROOT:-/usr/x86_64-w64-mingw32/sys-root/mingw}
"$mingw" -std=c11 -O2 -Wall -Wextra -Werror -static -Wl,--no-insert-timestamp \
    "$stdlib/native/ffi-launch-win64.c" "$stdlib/native/process-win64.c" -o "$suite/ailang-ffi-launch.exe"
bridge_version=$("$mingw" --version | sed -n '1p')
linker=$("$mingw" -print-prog-name=ld)
linker_version=$("$linker" --version | sed -n '1p')
libffi=$(sha256sum "$sysroot/lib/libffi.a")
compiler_hash=$(sha256sum "$suite/ailangc.exe")
sdk_version=$(sed -n 's/^version = "\([^"]*\)"$/\1/p' "$suite/stdlib/ailang.toml")
{
    printf 'target\t%s\n' "$target"
    printf 'compiler-sha256\t%s\n' "${compiler_hash%% *}"
    printf 'sdk-version\t%s\n' "$sdk_version"
    printf 'linker\tailangc native PE32+\n'
    printf 'bridge-compiler\t%s\n' "$bridge_version"
    printf 'bridge-linker\t%s\n' "$linker_version"
    printf 'libffi-static-sha256\t%s\n' "${libffi%% *}"
    if [ -r "$sysroot/lib/pkgconfig/libffi.pc" ]; then
        ffi_version=$(sed -n 's/^Version: *//p' "$sysroot/lib/pkgconfig/libffi.pc")
        printf 'libffi-version\t%s\n' "$ffi_version"
    fi
} > "$suite/build-info.tsv"
(cd "$suite" && sha256sum ailang.exe ailangc.exe ailang-build.exe ailang-fmt.exe ailang-ffi-launch.exe libailang-ffi.dll > SHA256SUMS)

python3 - "$suite" "$work/archive.zip" <<'PY'
import struct
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

root, archive = map(Path, sys.argv[1:])
for name in ("ailang.exe", "ailangc.exe", "ailang-build.exe", "ailang-fmt.exe", "ailang-ffi-launch.exe", "libailang-ffi.dll"):
    data = (root / name).read_bytes()
    if data[:2] != b"MZ":
        raise SystemExit(f"{name} is missing its DOS header")
    address, = struct.unpack_from("<I", data, 60)
    machine, = struct.unpack_from("<H", data, address + 4)
    kind, optional = struct.unpack_from("<HH", data, address + 22)
    if data[address:address + 4] != b"PE\0\0" or (machine, optional) != (0x8664, 0x20B):
        raise SystemExit(f"{name} is not an AMD64 PE32+ image")
    if bool(kind & 0x2000) != name.endswith(".dll"):
        raise SystemExit(f"{name} has the wrong executable type")

with ZipFile(archive, "w") as bundle:
    for path in sorted(root.rglob("*")):
        if path.is_file():
            name = path.relative_to(root).as_posix()
            item = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            item.compress_type = ZIP_DEFLATED
            item.external_attr = (0o100755 if name.endswith(".exe") else 0o100644) << 16
            bundle.writestr(item, path.read_bytes())
PY
checksum=$(sha256sum "$work/archive.zip")
printf '%s  %s\n' "${checksum%% *}" "$(basename -- "$archive")" > "$work/archive.sha256"
mv -T -- "$work/archive.zip" "$archive"
mv -T -- "$work/archive.sha256" "$archive.sha256"
printf 'Packaged %s SDK at %s\n' "$target" "$archive"
