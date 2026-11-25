#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
seed=${1:-target/native/ailangc}
installed=1
if [ "$#" -eq 0 ] && [ ! -x "$seed" ]; then
    sha256sum --check bootstrap/seed/SHA256SUMS
    seed=bootstrap/seed/ailangc-linux-x86_64
    installed=0
fi
root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT

cp "$seed" "$root/seed"
sed 's/^export function /function /' bootstrap/lexer.ail > "$root/compiler.ail"
cat bootstrap/frontend.ail bootstrap/types.ail bootstrap/enums.ail bootstrap/ownership.ail bootstrap/tasks.ail bootstrap/records.ail bootstrap/state.ail bootstrap/state-replay.ail bootstrap/trace.ail bootstrap/migrations.ail bootstrap/units.ail bootstrap/packages.ail bootstrap/ffi-adapters.ail bootstrap/safe.ail bootstrap/generation.ail bootstrap/stdlib.ail bootstrap/aot.ail bootstrap/ailangc.ail >> "$root/compiler.ail"
cp examples/script/hello.ail examples/script/echo.ail "$root/"
printf 'AILang\000\377\n' > "$root/input"

isolated() {
    bwrap --unshare-all --die-with-parent --clearenv --bind "$root" / --chdir / "$@"
}

check_image() {
    readelf -lW "$1" > "$root/program-headers"
    readelf -dW "$1" > "$root/dynamic-section"
    if grep -q INTERP "$root/program-headers" || grep -q NEEDED "$root/dynamic-section"; then
        printf '%s\n' "Unexpected runtime dependency in $1" >&2
        exit 1
    fi
}

check_image "$root/seed"
isolated /seed /compiler.ail -o /stage1
isolated /stage1 /compiler.ail -o /stage2
isolated /stage2 /compiler.ail -o /stage3
cmp "$root/stage2" "$root/stage3"
if [ "$installed" = 1 ]; then cmp "$root/stage3" "$root/seed"; fi

for example in hello echo; do
    isolated /stage3 "/$example.ail" -o "/$example"
    check_image "$root/$example"
done
isolated /hello > "$root/result"
printf 'Привет, AILang!\n' > "$root/expected"
cmp "$root/result" "$root/expected"
isolated /echo < "$root/input" > "$root/result"
cmp "$root/result" "$root/input"
check_image "$root/stage3"

cp examples/position.ail examples/position-regression.ail examples/late-packet.trace "$root/"
sh bootstrap/rules-source.sh > "$root/packet-common.ail"
cat "$root/packet-common.ail" native/packet-compile.ail > "$root/packet-compile.ail"
isolated /stage3 /packet-compile.ail -o /packet-compile
isolated /packet-compile /position.ail /position-regression.ail > "$root/predicates.ail"
cat "$root/packet-common.ail" "$root/predicates.ail" native/packet-replay.ail > "$root/packet-replay.ail"
isolated /stage3 /packet-replay.ail -o /packet-replay
isolated /packet-replay /late-packet.trace /position.ail /position-regression.ail > "$root/packet.actual"
IFS= read -r status < "$root/packet.actual"
[ "$status" = 1 ]
grep -Fxq 'First behavioral difference at event 2: 11:55 12:02 P2' "$root/packet.actual"
grep -Fxq 'candidate: position_stays_fresh VIOLATED at event 2 (after.measured_at >= before.measured_at)' "$root/packet.actual"
grep -Fxq '  12:00 12:01 P1' "$root/packet.actual"
grep -Fxq '  11:55 12:02 P2' "$root/packet.actual"
check_image "$root/packet-compile"
check_image "$root/packet-replay"
sha256sum "$root/stage2" "$root/stage3"
printf '%s\n' 'Native self-hosting and Packet replay verified in a container with only AILang binaries and test data.'
