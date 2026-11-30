#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
seed=${1:-target/native/ailac}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

cp "$seed" "$work/ailac"
cp -R stdlib "$work/stdlib"
cp tests/native/files.aila "$work/files.aila"
isolated() {
    bwrap --unshare-all --die-with-parent --clearenv --bind "$work" / --chdir / \
        --dir /dev --dev-bind /dev/full /dev/full "$@"
}
isolated /ailac /files.aila -o /files

AILAC="$seed" native/aila build --manifest-path tools/build/aila.toml --target-dir "$work/builder"
mkdir -p "$work/application/src"
printf '%s\n' '[package]' 'name = "files-sdk"' 'version = "0.1.0"' > "$work/application/aila.toml"
cat > "$work/application/src/main.aila" <<'AILA'
import { fileOpen } from "std/fs";
copyBytes(3000, "/absent\0");
if (fileOpen(3000) !== -2) { fail(); }
write("std works\n");
AILA
isolated /builder/debug/aila-build /ailac build --manifest-path /application/aila.toml
isolated /application/target/debug/files-sdk > "$work/result"
printf 'std works\n' > "$work/expected"
cmp "$work/result" "$work/expected"
printf '%s\n' '// SDK implementation changed' >> "$work/stdlib/src/fs.aila"
isolated /builder/debug/aila-build /ailac build --manifest-path /application/aila.toml 2> "$work/rebuild"
grep -Fxq 'rebuild: /stdlib/src/fs.aila' "$work/rebuild"
isolated /application/target/debug/files-sdk > "$work/result"
cmp "$work/result" "$work/expected"

printf 'A\000\377' > "$work/input"
: > "$work/empty"
printf 'old\n' > "$work/journal"
printf 'old' > "$work/config"
printf 'untouched' > "$work/.config.busy"
ln -s input "$work/link"
isolated /files > "$work/result"
printf 'files ok\n' > "$work/expected"
cmp "$work/result" "$work/expected"
printf 'old\nnew\n' > "$work/expected"
cmp "$work/journal" "$work/expected"
printf 'untouched' > "$work/expected"
cmp "$work/.config.busy" "$work/expected"
[ ! -e "$work/.config.tmp" ]
[ "$(stat -c %s "$work/config")" = 5000 ]
[ "$(stat -c %a "$work/config")" = 600 ]
od -An -v -tu1 "$work/config" | awk '
    { for (indexInLine = 1; indexInLine <= NF; indexInLine++) {
        if ($indexInLine != offset % 256) exit 1
        offset++
    } }
    END { if (offset != 5000) exit 1 }
'

cp "$work/config" "$work/previous"
(
    cd "$work"
    trap '' XFSZ
    ulimit -f 1
    ./files limited
)
cmp "$work/config" "$work/previous"
[ ! -e "$work/.config.tmp" ]
isolated --size 4096 --tmpfs /disk /files full

(
    cd "$work"
    : > denied
    chmod 000 denied
    if [ "$(id -u)" = 0 ]; then
        chmod a+x . files
        setpriv --reuid 65534 --regid 65534 --clear-groups ./files access
    else
        ./files access
    fi
)
printf '%s\n' 'Native file I/O, partial operations, ENOSPC, EACCES and replacement verified.'
