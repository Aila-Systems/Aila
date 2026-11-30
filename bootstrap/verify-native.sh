#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
seed=${1:-target/native/ailac}
installed=1
if [ "$#" -eq 0 ] && [ ! -x "$seed" ]; then
    sha256sum --check bootstrap/seed/SHA256SUMS
    seed=bootstrap/seed/ailac-linux-x86_64
    installed=0
fi
root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT

selected=$(sh bootstrap/prepare-seed.sh "$seed" "$root")
if [ "$selected" != "$(realpath "$seed")" ]; then
    installed=0
fi
cp "$selected" "$root/seed"
mkdir -p "$root/compiler" "$root/tools/build/src" "$root/tools/rule-text/src" \
    "$root/toolchain-probe/src" "$root/toolchain-probe/tests"
cp -R compiler/aila.toml compiler/src "$root/compiler/"
cp tools/build/aila.toml tools/build/*.aila "$root/tools/build/"
cp tools/build/src/main.aila "$root/tools/build/src/"
cp tools/rule-text/aila.toml "$root/tools/rule-text/"
cp tools/rule-text/src/*.aila "$root/tools/rule-text/src/"
cp -R stdlib "$root/stdlib"
cp examples/script/hello.aila examples/script/echo.aila "$root/"
printf 'Aila\000\377\n' > "$root/input"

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
isolated /seed --package --manifest-path /compiler/aila.toml -o /stage1
isolated /stage1 --package --manifest-path /compiler/aila.toml -o /stage2
isolated /stage2 --package --manifest-path /compiler/aila.toml -o /stage3
cmp "$root/stage2" "$root/stage3"
if [ "$installed" = 1 ]; then cmp "$root/stage3" "$root/seed"; fi
isolated /stage3 --safe --check /compiler/src/core-operands.aila
cat > "$root/compiler/src/core-operands-probe.aila" <<'AIL'
import { operandRoles, loweredOperandRoles } from "./core-operands.aila";
if (operandRoles(2) !== 9 || operandRoles(34) !== 53 || loweredOperandRoles(19) !== 43) { fail(); }
AIL
isolated /stage3 --safe /compiler/src/core-operands-probe.aila -o /core-operands-probe
isolated /core-operands-probe
unsafe=/compiler/src/unsafe-core-operands.aila
cp "$root/compiler/src/core-operands.aila" "$root$unsafe"
printf '%s\n' 'export function badOperand() { return memory[0]; }' >> "$root$unsafe"
status=0
isolated /stage3 --safe --check "$unsafe" > "$root/unsafe.out" 2> "$root/unsafe.err" || status=$?
[ "$status" = 2 ]
grep -Fq "SAFE001 raw operation is unavailable in safe mode 'memory'" "$root/unsafe.err"
isolated /stage3 /tools/build/src/main.aila -o /bootstrap-build
isolated /bootstrap-build /stage3 build --manifest-path /tools/build/aila.toml
builder=/tools/build/target/debug/aila-build
check_image "$root$builder"
printf '%s\n' '[package]' 'name = "probe"' 'version = "0.1.0"' > "$root/toolchain-probe/aila.toml"
cp examples/script/hello.aila "$root/toolchain-probe/src/main.aila"
printf '%s\n' 'write("native test ok\n");' > "$root/toolchain-probe/tests/case.aila"
isolated "$builder" /stage3 build --manifest-path /toolchain-probe/aila.toml 2> "$root/builder.log"
check_image "$root/toolchain-probe/target/debug/probe"
isolated /toolchain-probe/target/debug/probe > "$root/built.actual"
printf 'Привет, Aila!\n' > "$root/built.expected"
cmp "$root/built.expected" "$root/built.actual"
isolated "$builder" /stage3 test --manifest-path /toolchain-probe/aila.toml \
    > "$root/builder.test" 2>> "$root/builder.log"
grep -Fxq 'native test ok' "$root/builder.test"
grep -Fxq 'PASS case.aila' "$root/builder.log"

for example in hello echo; do
    isolated /stage3 "/$example.aila" -o "/$example"
    check_image "$root/$example"
done
isolated /hello > "$root/result"
printf 'Привет, Aila!\n' > "$root/expected"
cmp "$root/result" "$root/expected"
isolated /echo < "$root/input" > "$root/result"
cmp "$root/result" "$root/input"
printf '%s\n' 'const value = 1;' 'value = 2;' > "$root/invalid.aila"
status=0
isolated /stage3 /invalid.aila -o /invalid > "$root/invalid.out" 2> "$root/invalid.err" || status=$?
[ "$status" = 2 ]
[ ! -e "$root/invalid" ]
grep -Fxq "2:1: cannot assign to const 'value'" "$root/invalid.err"
check_image "$root/stage3"

for package in tools/packet examples/packet; do
    mkdir -p "$root/$package"
    cp -R "$package/aila.toml" "$package/src" "$root/$package/"
done
for tool in core-assembler probe format; do
    mkdir -p "$root/tools/$tool"
    cp -R "tools/$tool/aila.toml" "tools/$tool/src" "$root/tools/$tool/"
done
isolated "$builder" /stage3 build --manifest-path /tools/format/aila.toml
formatter=/tools/format/target/debug/aila-fmt
check_image "$root$formatter"
printf 'write  ("native fmt ok\\n") ;\n' > "$root/unformatted.aila"
isolated "$formatter" auto /unformatted.aila /unformatted.aila > "$root/formatted.aila"
printf 'write("native fmt ok\\n");\n' > "$root/formatted.expected"
cmp "$root/formatted.expected" "$root/formatted.aila"
cp examples/packet/position.aila examples/packet/position-regression.aila \
    examples/packet/late-packet.trace "$root/examples/packet/"
isolated "$builder" /stage3 build --manifest-path /tools/packet/aila.toml
isolated "$builder" /stage3 build --manifest-path /examples/packet/aila.toml
packet=/examples/packet
replay=$packet/target/debug/packet-replay
isolated "$replay" "$packet/late-packet.trace" "$packet/position.aila" "$packet/position-regression.aila" \
    > "$root/packet.actual"
IFS= read -r status < "$root/packet.actual"
[ "$status" = 1 ]
grep -Fxq 'First behavioral difference at event 2: 11:55 12:02 P2' "$root/packet.actual"
grep -Fxq 'candidate: position_stays_fresh VIOLATED at event 2 (after.measured_at >= before.measured_at)' "$root/packet.actual"
grep -Fxq '  12:00 12:01 P1' "$root/packet.actual"
grep -Fxq '  11:55 12:02 P2' "$root/packet.actual"
check_image "$root/tools/packet/target/debug/packet-compile"
check_image "$root$replay"
sha256sum "$root/stage2" "$root/stage3"
printf '%s\n' 'Modular native self-hosting, package builds and Packet replay verified in an isolated root.'
