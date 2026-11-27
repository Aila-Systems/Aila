#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
package=examples/telemetry-normalizer
manifest=$package/ailang.toml
host=x86_64-unknown-linux-gnu
arm=aarch64-unknown-linux-gnu
windows=x86_64-pc-windows-msvc

native/ailang compile "$package/fixture.ail" "$work/fixture"
"$work/fixture" > "$work/old.ailtr"
printf '230 1\n' > "$work/expected"
for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang build ${flag:+"$flag"} --manifest-path "$manifest" --target-dir "$work/build" --target "$host"
    "$work/build/$host/$profile/telemetry-normalizer" < "$work/old.ailtr" > "$work/result" 2> "$work/diagnostic"
    cmp "$work/expected" "$work/result"
    grep -Fxq 'platform linux/x86_64' "$work/diagnostic"
    grep -Fxq 'migration sensor.reading@1->2:toTenths' "$work/diagnostic"
done

for target in "$arm" "$windows"; do
    native/ailang check --manifest-path "$manifest" --target-dir "$work/build" --target "$target"
done
printf '%s\n' 'Telemetry schema generator, native AILTR migration and target-specific source analysis verified.'
