#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=$PWD
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export AILANGC="$compiler"
native/ailang build --manifest-path tools/build/ailang.toml --target-dir "$work/builder"
export AILANGBUILD="$work/builder/debug/ailang-build"
"$compiler" tests/native/process.ail -o "$work/process-test"
"$work/process-test" "$work/process-output" 2> "$work/process-error" || { cat "$work/process-error" >&2; exit 1; }
"$work/process-test" "$work/process-output-closed" 0<&- 1>&- 2> "$work/process-error" || { cat "$work/process-error" >&2; exit 1; }

readelf -lW "$AILANGBUILD" > "$work/headers"
if grep -q INTERP "$work/headers"; then exit 1; fi

cli() {
    directory=$1
    shift
    (cd "$directory" && "$project/native/ailang" "$@")
}

cli "$work" new sample
cli "$work" new util --lib
cli "$work/sample" run --target-dir "$work/new-app" > "$work/actual"
printf 'Hello, AILang!\n' > "$work/expected"
cmp "$work/expected" "$work/actual"
cli "$work/util" build
[ ! -e "$work/util/target" ]
[ -f "$work/util/src/lib.ail" ]
cat >> "$work/sample/ailang.toml" <<'TOML'

[dependencies]
util = { path = "../util" }
TOML
cat > "$work/sample/src/main.ail" <<'AILANG'
import { answer } from "util";
if (argument(1, 1000) !== 11 || argument(2, 2000) !== 0) { fail(); }
if (memory[1000] !== 104 || memory[1010] !== 100 || answer() !== 42) { fail(); }
write("arguments ok\n");
AILANG
cli "$work/sample/src" check
[ ! -e "$work/sample/target" ]
ln -s "$compiler" "$work/cache-compiler"
(cd "$work/sample/src" && PATH="$work:$PATH" cache-compiler --dependencies --package) > "$work/dependencies"
tr '\000' '\n' < "$work/dependencies" > "$work/dependency-paths"
grep -Fxq "$compiler" "$work/dependency-paths"
grep -Fxq "$work/sample/src/main.ail" "$work/dependency-paths"
grep -Fxq "$work/util/src/lib.ail" "$work/dependency-paths"
cli "$work" build --manifest-path "$work/sample/ailang.toml"
debug=$work/sample/target/debug/sample
release=$work/sample/target/release/sample
cp "$debug" "$work/old"
cached_inode=$(stat -c %i "$debug")
cli "$work/sample/src" build 2> "$work/cache.err"
[ ! -s "$work/cache.err" ]
[ "$(stat -c %i "$debug")" = "$cached_inode" ]

printf '%s\n' '// dependency body changed' >> "$work/util/src/lib.ail"
cli "$work/sample" build 2> "$work/cache.err"
grep -Fxq "rebuild: $work/util/src/lib.ail" "$work/cache.err"
[ "$(stat -c %i "$debug")" != "$cached_inode" ]
sed -i '$d' "$work/util/src/lib.ail"
cli "$work/sample" build 2> "$work/cache.err"
grep -Fxq "rebuild: $work/util/src/lib.ail" "$work/cache.err"

printf '\n# build parameters\n' >> "$work/sample/ailang.toml"
cli "$work/sample" build 2> "$work/cache.err"
grep -Fxq "rebuild: $work/sample/ailang.toml" "$work/cache.err"
printf 'incomplete' > "$debug"
cli "$work/sample" build 2> "$work/cache.err"
grep -Fxq "rebuild: $debug" "$work/cache.err"
cmp "$debug" "$work/old"

cli "$work/sample/src" run -- 'hello world' '' > "$work/actual"
printf 'arguments ok\n' > "$work/expected"
cmp "$work/expected" "$work/actual"
cp "$compiler" "$work/ailangc"
bwrap --unshare-all --die-with-parent --clearenv --bind "$work" / --chdir /sample/src \
    /builder/debug/ailang-build /ailangc run -- 'hello world' '' > "$work/actual"
cmp "$work/expected" "$work/actual"
cli "$work/sample" run --release -- 'hello world' '' > "$work/actual"
cmp "$work/expected" "$work/actual"
[ -x "$release" ]
if cmp -s "$debug" "$release"; then
    printf '%s\n' 'Release mode did not change the generated image.' >&2
    exit 1
fi

printf '%s\n' 'unknownFunction();' >> "$work/sample/src/main.ail"
status=0
cli "$work/sample" build > "$work/actual" 2> "$work/error" || status=$?
[ "$status" = 2 ]
grep -Fq 'unknown function' "$work/error"
cmp "$debug" "$work/old"
if find "$work/sample/target/debug" -name '.ailang-*' -print | grep -q .; then exit 1; fi
sed -i '$d' "$work/sample/src/main.ail"

mkdir "$work/sample/tests"
printf '%s\n' 'fail();' > "$work/sample/tests/b.ail"
cat > "$work/sample/tests/a.ail" <<'AILANG'
import { answer } from "util";
copyBytes(1000, "ailang.toml\0");
if (answer() !== 42 || linuxIo(42, 1000, 0, 0) < 0) { fail(); }
AILANG
status=0
cli "$work/sample/src" test > "$work/actual" 2> "$work/error" || status=$?
[ "$status" = 2 ]
grep -Fxq 'PASS a.ail' "$work/error"
grep -Fxq 'FAIL b.ail (exit 2)' "$work/error"
grep -Fxq '1 passed, 1 failed' "$work/error"
printf '%s\n' 'write("passed\n");' > "$work/sample/tests/b.ail"
cli "$work/sample" test > "$work/actual" 2> "$work/error"
grep -Fxq '2 passed, 0 failed' "$work/error"

cat > "$work/sample/src/main.ail" <<'AILANG'
const size = copyBytes(1000, "/bin/false\0");
if (linuxIo(20, 1000, 0, size) < 0) { fail(); }
linuxIo(47, 0, 1, -1);
fail();
AILANG
status=0
cli "$work/sample" run || status=$?
[ "$status" = 1 ]

cp "$work/sample/ailang.toml" "$work/old.toml"
status=0
cli "$work" new sample 2> "$work/error" || status=$?
[ "$status" = 2 ]
cmp "$work/sample/ailang.toml" "$work/old.toml"
printf '%s\n' 'Native process handling and new, check, build, release, run and test commands verified.'
