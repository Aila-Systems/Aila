#!/bin/sh
set -eu
if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    printf '%s\n' 'usage: sh bootstrap/package-sdk.sh OUTPUT.tar.gz [INSTALLED_AILANGC]' >&2
    exit 2
fi
archive=$(realpath -m -- "$1")
cd "$(dirname "$0")/.."
compiler=$(realpath -e -- "${2:-target/native/ailangc}")
installed=$(dirname -- "$compiler")
architecture=$("$compiler" --require-target backend --target native | tr -d '\000')
case "$architecture" in
    x86_64-unknown-linux-gnu) machine=3e00 ;;
    aarch64-unknown-linux-gnu) machine=b700 ;;
    riscv64-unknown-linux-gnu) machine=f300 ;;
    *)
        printf 'Native SDK packaging is unavailable for %s\n' "$architecture" >&2
        exit 2
        ;;
esac

destination=$(dirname -- "$archive")
mkdir -p -- "$destination"
work=$(mktemp -d "$destination/.ailang-release.XXXXXX")
trap 'rm -rf -- "$work"' EXIT
release=$work/sdk
mkdir "$release"
"$compiler" --package --manifest-path tools/cli/ailang.toml -o "$release/ailang"
cp -p -- "$compiler" "$release/ailangc"
cp -p -- "$installed/ailang-build" "$installed/ailang-fmt" "$release/"
cp -a -- "$(realpath -e -- "$installed/stdlib")" "$release/stdlib"

comparison=$release/share/ailang
mkdir -p "$comparison/native"
: > "$comparison/.installed-sdk"
install -m 0755 native/ailang "$comparison/native/ailang"
install -m 0644 native/compare-report.awk "$comparison/native/compare-report.awk"
for package in examples/packet tools/packet tools/rule-text; do
    mkdir -p "$comparison/$package"
    cp -R "$package/ailang.toml" "$package/src" "$comparison/$package/"
done

for tool in ailang ailangc ailang-build ailang-fmt; do
    test -x "$release/$tool"
    if [ "$(od -An -j18 -N2 -tx1 "$release/$tool" | tr -d ' \n')" != "$machine" ]; then
        printf 'Architecture of %s does not match %s.\n' "$tool" "$architecture" >&2
        exit 2
    fi
    readelf -lW "$release/$tool" > "$work/headers"
    readelf -dW "$release/$tool" > "$work/dynamic"
    if grep -q INTERP "$work/headers" || grep -q NEEDED "$work/dynamic"; then
        printf '%s requires a dynamic interpreter or library.\n' "$tool" >&2
        exit 2
    fi
done

compiler_hash=$(sha256sum "$release/ailangc")
launcher_version=$(sed -n 's/^version = "\([^"]*\)"$/\1/p' tools/cli/ailang.toml)
sdk_version=$(sed -n 's/^version = "\([^"]*\)"$/\1/p' "$release/stdlib/ailang.toml")
test -n "$launcher_version"
test -n "$sdk_version"
{
    printf 'target\t%s\n' "$architecture"
    printf 'compiler-sha256\t%s\n' "${compiler_hash%% *}"
    printf 'launcher-version\t%s\n' "$launcher_version"
    printf 'sdk-version\t%s\n' "$sdk_version"
    printf '%s\n' 'linker	ailangc native ELF64' 'dynamic-libraries	none'
} > "$release/build-info.tsv"
(cd "$release" && sha256sum ailang ailangc ailang-build ailang-fmt > SHA256SUMS)

tar --format=gnu --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
    -cf "$work/sdk.tar" -C "$release" .
gzip -n -c "$work/sdk.tar" > "$work/sdk.tar.gz"
checksum=$(sha256sum "$work/sdk.tar.gz")
printf '%s  %s\n' "${checksum%% *}" "$(basename -- "$archive")" > "$work/archive.sha256"
mv -T -- "$work/sdk.tar.gz" "$archive"
mv -T -- "$work/archive.sha256" "$archive.sha256"
printf 'Packaged %s SDK at %s\n' "$architecture" "$archive"
