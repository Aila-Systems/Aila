#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
seed=${1:-target/native/ailangc}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

cp "$seed" "$work/ailangc"
cp -R stdlib "$work/stdlib"
cp tests/native/files.ail "$work/files.ail"
isolated() {
    bwrap --unshare-all --die-with-parent --clearenv --bind "$work" / --chdir / \
        --dir /dev --dev-bind /dev/full /dev/full "$@"
}
isolated /ailangc /files.ail -o /files

AILANGC="$seed" native/ailang build --manifest-path tools/build/ailang.toml --target-dir "$work/builder"
mkdir -p "$work/application/src"
printf '%s\n' '[package]' 'name = "files-sdk"' 'version = "0.1.0"' > "$work/application/ailang.toml"
cat > "$work/application/src/main.ail" <<'AILANG'
import { fileOpen } from "std/fs";
copyBytes(3000, "/absent\0");
if (fileOpen(3000) !== -2) { fail(); }
write("std works\n");
AILANG
isolated /builder/debug/ailang-build /ailangc build --manifest-path /application/ailang.toml
isolated /application/target/debug/files-sdk > "$work/result"
printf 'std works\n' > "$work/expected"
cmp "$work/result" "$work/expected"
printf '%s\n' '// SDK implementation changed' >> "$work/stdlib/src/fs.ail"
isolated /builder/debug/ailang-build /ailangc build --manifest-path /application/ailang.toml 2> "$work/rebuild"
grep -Fxq 'rebuild: /stdlib/src/fs.ail' "$work/rebuild"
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
