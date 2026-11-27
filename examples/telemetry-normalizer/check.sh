#!/bin/sh
set -eu
case $#:${1:-} in
    0:|1:--verify-generator-inputs) ;;
    *) printf '%s\n' 'usage: sh examples/telemetry-normalizer/check.sh [--verify-generator-inputs]' >&2; exit 2 ;;
esac
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
package=examples/telemetry-normalizer
manifest=$package/ailang.toml
host=x86_64-unknown-linux-gnu
arm=aarch64-unknown-linux-gnu
windows=x86_64-pc-windows-msvc
riscv=riscv64-unknown-linux-gnu
macos=aarch64-apple-darwin
runner=${AILANG_AARCH64_RUNNER:-}
windows_runner=${AILANG_WINDOWS_RUNNER:-}
riscv_runner=${AILANG_RISCV64_RUNNER:-}
macos_runner=${AILANG_MACOS_RUNNER:-}

native/ailang compile "$package/fixture.ail" "$work/fixture"
native/ailang compile "$package/fixture.ail" "$work/fixture-arm" --target "$arm"
"$work/fixture" > "$work/old.ailtr"
if [ -n "$runner" ]; then
    "$runner" "$work/fixture-arm" > "$work/arm.ailtr"
    cmp "$work/old.ailtr" "$work/arm.ailtr"
fi
if [ -n "$windows_runner" ]; then
    native/ailang compile "$package/fixture.ail" "$work/fixture-win.exe" --target "$windows"
    "$windows_runner" "$work/fixture-win.exe" > "$work/windows.ailtr"
    cmp "$work/old.ailtr" "$work/windows.ailtr"
fi
if [ -n "$riscv_runner" ]; then
    native/ailang compile "$package/fixture.ail" "$work/fixture-riscv" --target "$riscv"
    "$riscv_runner" "$work/fixture-riscv" > "$work/riscv.ailtr"
    cmp "$work/old.ailtr" "$work/riscv.ailtr"
fi
if [ -n "$macos_runner" ]; then
    native/ailang compile "$package/fixture.ail" "$work/fixture-macos" --target "$macos"
    "$macos_runner" "$work/fixture-macos" > "$work/macos.ailtr"
    cmp "$work/old.ailtr" "$work/macos.ailtr"
fi
head -c -1 "$work/old.ailtr" > "$work/truncated.ailtr"
printf '230 1\n' > "$work/expected"

check_replay() {
    platform=$1
    shift
    "$@" < "$work/old.ailtr" > "$work/result" 2> "$work/diagnostic"
    cmp "$work/expected" "$work/result"
    grep -Fxq "platform $platform" "$work/diagnostic"
    grep -Fxq 'migration sensor.reading@1->2:toTenths' "$work/diagnostic"

    status=0
    "$@" < "$work/truncated.ailtr" > "$work/result" 2> "$work/diagnostic" || status=$?
    [ "$status" = 2 ]
    [ ! -s "$work/result" ]
    printf 'platform %s\nuncaught exception: -2001\n' "$platform" > "$work/expected-diagnostic"
    cmp "$work/expected-diagnostic" "$work/diagnostic"
}

for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    image=$profile/telemetry-normalizer
    host_image=$work/build/$host/$image
    arm_image=$work/build/$arm/$image
    native/ailang build ${flag:+"$flag"} --manifest-path "$manifest" --target-dir "$work/build" --target "$host" "$@"
    inode=$(stat -c %i "$host_image")
    sha256sum "$host_image" > "$work/host.sha256"
    native/ailang build ${flag:+"$flag"} --manifest-path "$manifest" --target-dir "$work/build" --target "$arm" "$@"
    native/ailang build ${flag:+"$flag"} --manifest-path "$manifest" --target-dir "$work/build" --target "$host" "$@"
    [ "$(stat -c %i "$host_image")" = "$inode" ]
    sha256sum --status -c "$work/host.sha256"

    check_replay linux/x86_64 "$host_image"
    printf '%s %s BUILT RUN PASS (native)\n' "$host" "$profile"
    if [ -n "$runner" ]; then
        check_replay linux/aarch64 "$runner" "$arm_image"
        printf '%s %s BUILT RUN PASS (%s)\n' "$arm" "$profile" "$runner"
    else
        printf '%s %s BUILT RUN BLOCKED (no runner)\n' "$arm" "$profile"
    fi
    if [ -n "$windows_runner" ]; then
        native/ailang build ${flag:+"$flag"} --manifest-path "$manifest" --target-dir "$work/build" --target "$windows" "$@"
        check_replay windows/x86_64 "$windows_runner" "$work/build/$windows/$image.exe"
        printf '%s %s BUILT RUN PASS (%s)\n' "$windows" "$profile" "$windows_runner"
    fi
    if [ -n "$riscv_runner" ]; then
        native/ailang build ${flag:+"$flag"} --manifest-path "$manifest" --target-dir "$work/build" --target "$riscv" "$@"
        check_replay linux/riscv64 "$riscv_runner" "$work/build/$riscv/$image"
        printf '%s %s BUILT RUN PASS (%s)\n' "$riscv" "$profile" "$riscv_runner"
    fi
    if [ -n "$macos_runner" ] || [ "${AILANG_CHECK_MACOS:-}" = 1 ]; then
        native/ailang build ${flag:+"$flag"} --manifest-path "$manifest" --target-dir "$work/build" --target "$macos" "$@"
        if [ -n "$macos_runner" ]; then
            check_replay macos/aarch64 "$macos_runner" "$work/build/$macos/$image"
            printf '%s %s BUILT RUN PASS (%s)\n' "$macos" "$profile" "$macos_runner"
        else
            printf '%s %s BUILT RUN BLOCKED (no runner)\n' "$macos" "$profile"
        fi
    fi
done

native/ailang check --manifest-path "$manifest" --target-dir "$work/build" --target "$windows" "$@"
printf '%s\n' 'Telemetry generation, target-specific builds and AILTR replay verified.'
