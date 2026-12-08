#!/bin/sh
set -eu
if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    printf '%s\n' 'usage: sh bootstrap/package-sdk.sh OUTPUT.tar.gz [INSTALLED_AILAC]' >&2
    exit 2
fi
archive=$(realpath -m -- "$1")
cd "$(dirname "$0")/.."
compiler=$(realpath -e -- "${2:-target/native/ailac}")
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
work=$(mktemp -d "$destination/.aila-release.XXXXXX")
trap 'rm -rf -- "$work"' EXIT
release=$work/sdk
mkdir "$release"
cp -p -- LICENSE "$release/LICENSE"
"$compiler" --package --manifest-path tools/cli/aila.toml -o "$release/aila"
cp -p -- "$compiler" "$release/ailac"
cp -p -- "$installed/aila-build" "$installed/aila-fmt" "$release/"
cp -a -- "$(realpath -e -- "$installed/stdlib")" "$release/stdlib"

comparison=$release/share/aila
mkdir -p "$comparison/native/replay"
: > "$comparison/.installed-sdk"
install -m 0755 native/aila "$comparison/native/aila"
install -m 0644 native/compare-report.awk "$comparison/native/compare-report.awk"
install -m 0644 native/replay/*.py "$comparison/native/replay/"
for package in examples/packet examples/state-transport examples/maybe tools/packet tools/rule-text; do
    mkdir -p "$comparison/$package"
    cp -R "$package/aila.toml" "$package/src" "$comparison/$package/"
done
install -m 0644 examples/maybe/read-decision-trace.aila "$comparison/examples/maybe/read-decision-trace.aila"

for tool in aila ailac aila-build aila-fmt; do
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

compiler_hash=$(sha256sum "$release/ailac")
launcher_version=$(sed -n 's/^version = "\([^"]*\)"$/\1/p' tools/cli/aila.toml)
sdk_version=$(sed -n 's/^version = "\([^"]*\)"$/\1/p' "$release/stdlib/aila.toml")
test -n "$launcher_version"
test -n "$sdk_version"
{
    printf 'target\t%s\n' "$architecture"
    printf 'compiler-sha256\t%s\n' "${compiler_hash%% *}"
    printf 'launcher-version\t%s\n' "$launcher_version"
    printf 'sdk-version\t%s\n' "$sdk_version"
    printf '%s\n' 'linker	ailac native ELF64' 'dynamic-libraries	none'
} > "$release/build-info.tsv"
(cd "$release" && sha256sum aila ailac aila-build aila-fmt > SHA256SUMS)

tar --format=gnu --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
    -cf "$work/sdk.tar" -C "$release" .
gzip -n -c "$work/sdk.tar" > "$work/sdk.tar.gz"
checksum=$(sha256sum "$work/sdk.tar.gz")
printf '%s  %s\n' "${checksum%% *}" "$(basename -- "$archive")" > "$work/archive.sha256"
mv -T -- "$work/sdk.tar.gz" "$archive"
mv -T -- "$work/archive.sha256" "$archive.sha256"
printf 'Packaged %s SDK at %s\n' "$architecture" "$archive"
