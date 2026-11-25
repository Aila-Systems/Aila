#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
out=${1:-target/native-bootstrap}
root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT

cp "$out/stage3/ailangc" "$root/seed"
cp "$out/compiler.ail" "$root/compiler.ail"
cp examples/script/hello.ail examples/script/echo.ail "$root/"
printf 'AILang\000\377\n' > "$root/input"

isolated() {
    bwrap --unshare-all --die-with-parent --clearenv --ro-bind "$root" / --chdir / "$@"
}

check_image() {
    readelf -lW "$1" > "$root/program-headers"
    readelf -dW "$1" > "$root/dynamic-section"
    if grep -q INTERP "$root/program-headers" || grep -q NEEDED "$root/dynamic-section"; then
        printf '%s\n' "Unexpected runtime dependency in $1" >&2
        exit 1
    fi
}

isolated /seed < "$root/compiler.ail" > "$root/stage2"
chmod +x "$root/stage2"
isolated /stage2 < "$root/compiler.ail" > "$root/stage3"
chmod +x "$root/stage3"
cmp "$root/stage2" "$root/stage3"
cmp "$root/stage3" "$root/seed"

for example in hello echo; do
    isolated /stage3 < "$root/$example.ail" > "$root/$example"
    chmod +x "$root/$example"
    check_image "$root/$example"
done
isolated /hello > "$root/result"
printf 'Привет, AILang!\n' > "$root/expected"
cmp "$root/result" "$root/expected"
isolated /echo < "$root/input" > "$root/result"
cmp "$root/result" "$root/input"
check_image "$root/stage3"
sha256sum "$root/stage2" "$root/stage3"
printf '%s\n' 'Native self-hosting verified in a container with only AILang binaries and test data.'
