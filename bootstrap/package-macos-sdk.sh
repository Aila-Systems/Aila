#!/bin/sh
set -eu
if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    printf '%s\n' 'usage: sh bootstrap/package-macos-sdk.sh OUTPUT.tar.gz [HOST_AILANGC]' >&2
    exit 2
fi
archive=$(python3 -c 'import pathlib, sys; print(pathlib.Path(sys.argv[1]).resolve())' "$1")
cd "$(dirname "$0")/.."
compiler=$(python3 -c 'import pathlib, sys; print(pathlib.Path(sys.argv[1]).resolve(strict=True))' \
    "${2:-target/native/ailangc}")
stdlib=$(python3 -c 'import pathlib, sys; print(pathlib.Path(sys.argv[1]).resolve(strict=True))' \
    "$(dirname "$compiler")/stdlib")
destination=$(dirname "$archive")
mkdir -p "$destination"
work=$(mktemp -d "$destination/.ailang-macos-sdk.XXXXXX")
trap 'rm -rf -- "$work"' EXIT
sdk=$work/sdk
mkdir "$sdk"
cp -R "$stdlib" "$sdk/stdlib"
target=aarch64-apple-darwin

compile() {
    "$compiler" --emit-object --package --manifest-path "$1" --target "$target" -o "$work/$2.o"
    sh "$sdk/stdlib/native/link-macos.sh" "$work/$2.o" "$sdk/$2"
}
compile compiler/ailang.toml ailangc
compile tools/cli/ailang.toml ailang
compile tools/build/ailang.toml ailang-build
compile tools/format/ailang.toml ailang-fmt

sdk_version=$(sed -n 's/^version = "\([^"]*\)"$/\1/p' "$sdk/stdlib/ailang.toml")
test -n "$sdk_version"
if [ -n "${DARWIN_ZIG:-}" ]; then
    linker="Zig $("$DARWIN_ZIG" version)"
    platform_sdk='Zig Darwin libc'
else
    if [ "$(uname -s)" = Darwin ]; then
        selected_sdk=${SDKROOT:-$(xcrun --sdk macosx --show-sdk-path)}
        driver=${DARWIN_CC:-$(xcrun --sdk macosx --find clang)}
    else
        selected_sdk=${SDKROOT:?set SDKROOT to the macOS SDK}
        driver=${DARWIN_CC:-clang}
    fi
    linker=$("$driver" --version | sed -n '1p')
    if [ -n "${DARWIN_LINKER:-}" ]; then linker=$("$DARWIN_LINKER" --version | sed -n '1p'); fi
    platform_sdk=$(basename "$selected_sdk")
fi
{
    printf 'target\t%s\n' "$target"
    printf 'sdk-version\t%s\n' "$sdk_version"
    printf 'linker\t%s\n' "$linker"
    printf 'target-sdk\t%s\n' "$platform_sdk"
    printf 'dynamic-libraries\t/usr/lib/libSystem.B.dylib\n'
} > "$sdk/build-info.tsv"

python3 - "$sdk" "$work" "$(basename "$archive")" <<'PY'
import gzip
import hashlib
import os
import struct
import sys
import tarfile
from pathlib import Path

sdk, work = map(Path, sys.argv[1:3])
archive_name = sys.argv[3]
tools = ("ailang", "ailangc", "ailang-build", "ailang-fmt")
checksums = {}
for name in tools:
    path = sdk / name
    data = path.read_bytes()
    magic, cpu, _, kind, count = struct.unpack_from("<5I", data)
    if (magic, cpu, kind) != (0xFEEDFACF, 0x0100000C, 2) or not os.access(path, os.X_OK):
        raise SystemExit(f"{name} is not an executable Mach-O arm64 image")
    position = 32
    commands = set()
    for _ in range(count):
        command, size = struct.unpack_from("<II", data, position)
        commands.add(command)
        position += size
    if not {0xE, 0x1D, 0x80000028}.issubset(commands) or b"/usr/lib/libSystem.B.dylib\0" not in data:
        raise SystemExit(f"{name} is missing its Darwin entry point, library or code signature")
    checksums[name] = hashlib.sha256(data).hexdigest()

with (sdk / "build-info.tsv").open("a") as metadata:
    metadata.write(f"compiler-sha256\t{checksums['ailangc']}\n")
(sdk / "SHA256SUMS").write_text("".join(f"{digest}  {name}\n" for name, digest in checksums.items()))

def normalize(entry):
    entry.uid = entry.gid = 0
    entry.uname = entry.gname = ""
    entry.mtime = 0
    return entry

archive = work / "sdk.tar.gz"
with archive.open("wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as zipped:
    with tarfile.open(fileobj=zipped, mode="w", format=tarfile.GNU_FORMAT) as bundle:
        for path in sorted(sdk.rglob("*")):
            bundle.add(path, arcname=path.relative_to(sdk).as_posix(), recursive=False, filter=normalize)
digest = hashlib.sha256(archive.read_bytes()).hexdigest()
(work / "archive.sha256").write_text(f"{digest}  {archive_name}\n")
PY

if [ -d "$archive" ] || [ -d "$archive.sha256" ]; then
    printf 'output names a directory: %s\n' "$archive" >&2
    exit 2
fi
mv -- "$work/sdk.tar.gz" "$archive"
mv -- "$work/archive.sha256" "$archive.sha256"
printf 'Packaged %s SDK at %s\n' "$target" "$archive"
