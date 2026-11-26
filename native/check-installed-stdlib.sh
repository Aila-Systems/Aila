#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailangc}")
installed=$(dirname "$compiler")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

mkdir -p "$work/stdlib" "$work/application/src"
cp -- "$compiler" "$work/ailangc"
cp -- "$installed/ailang-build" "$work/ailang-build"
cp -R -- "$installed/stdlib/." "$work/stdlib/"
cat > "$work/application/ailang.toml" <<'TOML'
[package]
name = "installed-sdk-probe"
version = "0.1.0"
mode = "safe"
TOML
cat > "$work/application/src/main.ail" <<'AILANG'
import { BigIntFactory } from "std/bigint";
import { I64PriorityQueue } from "std/priority-queue";
import { String, decodeUtf8 } from "std/string";

const large: String = decodeUtf8(Bytes("9223372036854775808"));
const expected: String = decodeUtf8(Bytes("9223372036854775809"));
const integers = new BigIntFactory(24);
const first = integers.parse(view large);
const one = integers.fromI64(1);
const result = first.plus(view one);
const text = result.format();
if (!text.equals(view expected)) { fail(); }

const priority = new I64PriorityQueue(2);
if (!(use priority).push(7, 12) || !(use priority).push(7, 34)) { fail(); }
const top = (use priority).pop();
const tail = (use priority).pop();
if (top.value() !== 12 || tail.value() !== 34) { fail(); }
write("installed SDK ok\n");
AILANG

isolated() {
    bwrap --unshare-all --die-with-parent --clearenv --bind "$work" / --chdir / "$@"
}

for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    isolated /ailang-build /ailangc build ${flag:+"$flag"} --manifest-path /application/ailang.toml
    [ "$(isolated "/application/target/$profile/installed-sdk-probe")" = 'installed SDK ok' ]
done
printf '%s\n' 'PASS installed SDK: separate safe package in an isolated root, debug and release'
