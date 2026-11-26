#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
. native/test-prerequisites.sh
require_example_commands localization "${CC:-cc}" pkg-config
pkg-config --exists libffi icu-uc icu-i18n 'libpcre2-8 >= 10.44' ||
    skip_example_check localization 'ICU4C, PCRE2 10.44+, or libffi development files are missing'
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
printf '%s\n' 'é' '1.234.567' '29. März 2026' 'de-DE: ä, z' 'sv-SE: z, ä' > "$work/expected"
for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    native/ailang test ${flag:+"$flag"} --manifest-path examples/localization/ailang.toml --target-dir "$work/build"
    native/ailang build ${flag:+"$flag"} --manifest-path examples/localization/ailang.toml --target-dir "$work/build"
    program=$work/build/$profile/localization
    LC_ALL=C TZ=Pacific/Kiritimati "$program" > "$work/first"
    LC_ALL=C.UTF-8 TZ=America/Los_Angeles "$program" > "$work/second"
    cmp "$work/first" "$work/second"
    head -n 1 "$work/first" | grep -E '^ICU [0-9.]+; Unicode [0-9.]+; CLDR [0-9.]+; PCRE2 [0-9.]+ \(Unicode [0-9.]+\)$'
    tail -n +2 "$work/first" > "$work/text"
    cmp "$work/expected" "$work/text"
done
printf '%s\n' 'PASS localization: Unicode/CLDR versions, explicit locale, grapheme/NFC and bounded regex'
