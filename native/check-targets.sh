#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=$PWD
export AILAC
AILAC=$(realpath "${1:-${AILAC:-target/native/ailac}}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
native_target=x86_64-unknown-linux-gnu
arm=aarch64-unknown-linux-gnu
windows=x86_64-pc-windows-msvc
riscv=riscv64-unknown-linux-gnu
foreign=aarch64-apple-darwin

env -u DARWIN_ZIG -u SDKROOT native/aila targets > "$work/cli-targets"
env -u DARWIN_ZIG -u SDKROOT "$AILAC" --targets > "$work/compiler-targets"
cmp "$work/cli-targets" "$work/compiler-targets"
awk -F '\t' -v native="$native_target" -v other="$foreign" -v arm="$arm" -v windows="$windows" -v riscv="$riscv" '
    $1 == native && $10 == "available" && $11 == "available" && $12 == "available" && $13 == "available" { host = 1 }
    $1 == other && $10 == "available" && $11 == "pending" && $12 == "pending" && $13 == "pending" { foreign = 1 }
    $1 == arm && $10 == "available" && $11 == "experimental" && $12 == "pending" && $13 == "pending" { arm_backend = 1 }
    $1 == windows && $10 == "available" && $11 == "experimental" && $12 == "pending" && $13 == "pending" { win_backend = 1 }
    $1 == riscv && $5 == "ELF64" && $6 == "rv64gc" && $10 == "available" && $11 == "experimental" && $12 == "pending" && $13 == "pending" { riscv_backend = 1 }
    END { exit !(host && foreign && arm_backend && win_backend && riscv_backend) }
' "$work/cli-targets"

native/aila compile examples/script/hello.aila "$work/default"
native/aila compile examples/script/hello.aila "$work/selected" --target "$native_target"
"$AILAC" examples/script/hello.aila -o "$work/native" --target native
cmp "$work/default" "$work/selected"
cmp "$work/default" "$work/native"

mkdir -p "$work/package/src" "$work/package/tests"
cat > "$work/aila.toml" <<'TOML'
[workspace]
members = ["package"]
TOML
cat > "$work/package/aila.toml" <<'TOML'
[package]
name = "target-demo"
version = "0.1.0"
mode = "safe"
TOML
cp examples/script/hello.aila "$work/package/src/main.aila"
printf '%s\n' 'if (false) { fail(); }' > "$work/package/tests/example.aila"
manifest=$work/package/aila.toml
cli=$project/native/aila
"$cli" build --manifest-path "$manifest" --target-dir "$work/default-build"
"$cli" build --target "$native_target" --manifest-path "$manifest" --target-dir "$work/native-build"
explicit=$work/native-build/$native_target/debug/target-demo
cmp "$work/default-build/debug/target-demo" "$explicit"
inode=$(stat -c %i "$explicit")
"$cli" build --target native --manifest-path "$manifest" --target-dir "$work/native-build"
[ "$(stat -c %i "$explicit")" = "$inode" ]
[ ! -e "$work/native-build/native" ]
"$cli" check --workspace --manifest-path "$work/aila.toml" --target "$native_target"
"$cli" test --target "$native_target" --manifest-path "$manifest"
"$cli" run --target "$native_target" --manifest-path "$manifest" > "$work/run"
"$work/default" > "$work/expected"
cmp "$work/expected" "$work/run"
"$AILAC" --dependencies "$work/package/src/main.aila" --target "$native_target" > "$work/dependencies"
tr '\0' '\n' < "$work/dependencies" | grep -Fxq "$work/package/src/main.aila"

check_failure() {
    code=$1
    shift
    status=0
    "$@" --diagnostics=json > "$work/stdout" 2> "$work/stderr" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/stdout" ]
    grep -Fq "\"code\":\"$code\"" "$work/stderr"
}

check_failure TARGET001 "$cli" build --manifest-path "$manifest" --target invalid-target
check_failure TARGET002 env -u DARWIN_ZIG -u SDKROOT "$cli" build --manifest-path "$manifest" --target "$foreign" --target-dir "$work/foreign"
[ ! -e "$work/foreign" ]
check_failure TARGET002 env -u DARWIN_ZIG -u SDKROOT "$AILAC" examples/script/hello.aila -o "$work/foreign-program" --target "$foreign"
[ ! -e "$work/foreign-program" ]
check_failure TARGET002 env -u DARWIN_ZIG -u SDKROOT "$AILAC" examples/script/hello.aila -o "$work/selected" --target "$foreign"
cmp "$work/default" "$work/selected"
check_failure TARGET004 "$cli" test --manifest-path "$manifest" --target "$arm"
"$cli" check --manifest-path "$manifest" --target "$foreign"
check_failure TARGET003 "$AILAC" --require-target sdk --target "$foreign"
"$AILAC" --require-target sdk --target "$native_target" > "$work/probe"
printf '%s\0' "$native_target" > "$work/target-name"
cmp "$work/probe" "$work/target-name"
for capability in ffi netlink; do
    "$AILAC" --require-target "$capability" --target "$native_target" > "$work/probe"
    cmp "$work/probe" "$work/target-name"
    for target in "$arm" "$windows" "$foreign" "$riscv"; do
        if [ "$capability" = ffi ]; then
            "$AILAC" --require-target ffi --target "$target" > "$work/probe"
            printf '%s\0' "$target" > "$work/cross-target-name"
            cmp "$work/probe" "$work/cross-target-name"
            continue
        fi
        check_failure TARGET006 "$AILAC" --require-target "$capability" --target "$target"
        case "$capability" in
            ffi) grep -Fq 'FFI adapters' "$work/stderr" ;;
            netlink) grep -Fq Netlink "$work/stderr" ;;
        esac
    done
done
mkdir "$work/bare"
cp "$AILAC" "$work/bare/ailac"
check_failure TARGET003 "$work/bare/ailac" --require-target sdk --target "$native_target"
printf '%s\n' 'Target registry, equivalent native compilation, and capability diagnostics verified.'
