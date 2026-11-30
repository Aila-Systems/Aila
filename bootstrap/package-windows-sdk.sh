#!/bin/sh
set -eu
if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    printf '%s\n' 'usage: sh bootstrap/package-windows-sdk.sh OUTPUT.zip [HOST_AILAC]' >&2
    exit 2
fi
archive=$(realpath -m -- "$1")
cd "$(dirname "$0")/.."
compiler=$(realpath -e -- "${2:-target/native/ailac}")
stdlib=$(realpath -e -- "$(dirname "$compiler")/stdlib")
destination=$(dirname -- "$archive")
mkdir -p -- "$destination"
work=$(mktemp -d "$destination/.aila-windows-sdk.XXXXXX")
trap 'rm -rf -- "$work"' EXIT
suite=$work/sdk
mkdir "$suite"
cp -p -- LICENSE "$suite/LICENSE"
cp -a -- "$stdlib" "$suite/stdlib"
target=x86_64-pc-windows-msvc

mingw=${MINGW_CC:-x86_64-w64-mingw32-gcc}
sysroot=${AILA_MINGW_SYSROOT:-/usr/x86_64-w64-mingw32/sys-root/mingw}
libffi_version=
if [ -r "$sysroot/lib/pkgconfig/libffi.pc" ]; then
    libffi_version=$(sed -n 's/^Version: *//p' "$sysroot/lib/pkgconfig/libffi.pc")
fi
libffi_license=${AILA_MINGW_LIBFFI_LICENSE:-}
if [ -z "$libffi_license" ]; then
    packaged_license=$sysroot/../../../share/licenses/mingw64-libffi/LICENSE
    if [ -s "$packaged_license" ]; then
        libffi_license=$packaged_license
    elif [ "$libffi_version" = 3.5.2 ]; then
        libffi_license=bootstrap/licenses/libffi-3.5.2.txt
    fi
fi
if [ ! -f "$libffi_license" ] || [ ! -r "$libffi_license" ] || [ ! -s "$libffi_license" ]; then
    printf '%s\n' 'Set AILA_MINGW_LIBFFI_LICENSE to the LICENSE file for the libffi being packaged.' >&2
    exit 2
fi
mkdir "$suite/licenses"
cp -- "$libffi_license" "$suite/licenses/libffi.txt"
cp -- "${AILA_MINGW_RUNTIME_NOTICE:-bootstrap/licenses/mingw-w64-runtime-13.0.0.txt}" "$suite/licenses/mingw-w64-runtime.txt"
cp -- bootstrap/licenses/GPL-3.0.txt bootstrap/licenses/GCC-Runtime-Exception-3.1.txt "$suite/licenses/"

compile() {
    manifest=$1
    tool=$2
    shift 2
    "$compiler" --package --manifest-path "$manifest" --target "$target" "$@" -o "$suite/$tool.exe"
}
compile compiler/aila.toml ailac
compile tools/cli/aila.toml aila --ffi
compile tools/build/aila.toml aila-build --ffi
compile tools/format/aila.toml aila-fmt
sh "$stdlib/native/build-ffi.sh" --windows "$stdlib/native/ffi.c" "$suite/libaila-ffi.dll"

"$mingw" -std=c11 -O2 -Wall -Wextra -Werror -static -Wl,--no-insert-timestamp \
    "$stdlib/native/ffi-launch-win64.c" "$stdlib/native/process-win64.c" -o "$suite/aila-ffi-launch.exe"
bridge_version=$("$mingw" --version | sed -n '1p')
linker=$("$mingw" -print-prog-name=ld)
linker_version=$("$linker" --version | sed -n '1p')
libffi=$(sha256sum "$sysroot/lib/libffi.a")
compiler_hash=$(sha256sum "$suite/ailac.exe")
sdk_version=$(sed -n 's/^version = "\([^"]*\)"$/\1/p' "$suite/stdlib/aila.toml")
{
    printf 'target\t%s\n' "$target"
    printf 'compiler-sha256\t%s\n' "${compiler_hash%% *}"
    printf 'sdk-version\t%s\n' "$sdk_version"
    printf 'linker\tailac native PE32+\n'
    printf 'bridge-compiler\t%s\n' "$bridge_version"
    printf 'bridge-linker\t%s\n' "$linker_version"
    printf 'libffi-static-sha256\t%s\n' "${libffi%% *}"
    if [ -n "$libffi_version" ]; then
        printf 'libffi-version\t%s\n' "$libffi_version"
    fi
} > "$suite/build-info.tsv"
(cd "$suite" && sha256sum aila.exe ailac.exe aila-build.exe aila-fmt.exe aila-ffi-launch.exe libaila-ffi.dll > SHA256SUMS)

python3 - "$suite" "$work/archive.zip" <<'PY'
import struct
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

root, archive = map(Path, sys.argv[1:])
for name in ("aila.exe", "ailac.exe", "aila-build.exe", "aila-fmt.exe", "aila-ffi-launch.exe", "libaila-ffi.dll"):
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
