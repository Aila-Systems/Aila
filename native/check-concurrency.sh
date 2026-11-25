#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=${1:-target/native/ailangc}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

"$compiler" tests/native/try.ail -o "$work/try"
timeout 10 "$work/try" > "$work/actual"
printf 'try ok\n' > "$work/expected"
cmp "$work/actual" "$work/expected"

cat native/files.ail native/sockets.ail tests/native/threads.ail > "$work/threads.ail"
"$compiler" "$work/threads.ail" -o "$work/threads"
printf A > "$work/a"
printf B > "$work/b"
timeout 10 bwrap --unshare-all --die-with-parent --clearenv --bind "$work" / --chdir / \
    /threads /a /b > "$work/actual"
awk 'BEGIN { for (i = 0; i < 5000; i++) printf "B"; print "";
             for (i = 0; i < 5000; i++) printf "A"; print ""; print "threads ok" }' > "$work/expected"
cmp "$work/actual" "$work/expected"

check_failure() {
    expected=$1
    status=0
    "$compiler" "$work/failure.ail" -o "$work/failure"
    timeout 5 "$work/failure" > "$work/actual" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/actual" ]
    grep -Fxq -- "$expected" "$work/error"
}

printf '%s\n' 'write("discard"); throw -2147483648 * 4294967295 - 2147483648;' > "$work/failure.ail"
check_failure 'uncaught exception: -9223372036854775808'
printf '%s\n' 'function work() { throw 19; } join(spawn work());' > "$work/failure.ail"
check_failure 'uncaught exception: 19'
printf '%s\n' 'function work() { return 1; } spawn work();' > "$work/failure.ail"
check_failure 'main exited with unjoined tasks'

status=0
printf '%s\n' 'try {}' > "$work/failure.ail"
"$compiler" "$work/failure.ail" -o "$work/failure" 2> "$work/error" || status=$?
[ "$status" = 2 ]
grep -Fq "expected 'catch' after 'try' block" "$work/error"

status=0
printf '%s\n' 'function work() { return 1; } join(spawn work());' > "$work/failure.ail"
"$compiler" "$work/failure.ail" -o "$work/failure" --ffi 2> "$work/error" || status=$?
[ "$status" = 2 ]
grep -Fq 'spawn and join require the standalone native runtime' "$work/error"

printf '%s\n' 'Native threads, thread-local I/O, atomic updates and try/catch verified.'
