#!/bin/sh
set -eu
if [ "$#" -ne 2 ]; then
    printf '%s\n' 'usage: sh native/check-stdlib-release.sh RELEASE_ZIP EVIDENCE_DIRECTORY' >&2
    exit 2
fi
archive=$(realpath "$1")
evidence=$(realpath -m "$2")
mkdir -p "$evidence"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
unset AILANGC AILANGBUILD AILANGFMT

(cd "$(dirname "$archive")" && sha256sum -- "$(basename "$archive")") > "$evidence/archive.sha256"
unzip -z "$archive" > "$evidence/archive-source.txt"
unzip -q "$archive" -d "$work"
cd "$work"
test ! -e target

require_release_link() {
    path=$1
    expected=$2
    if [ -L "$path" ]; then
        actual=$(readlink -- "$path")
        if [ "$actual" = "$expected" ] && [ -e "$path" ]; then return; fi
        description="symbolic link to '$actual'"
        if [ ! -e "$path" ]; then description="$description (dangling)"; fi
    elif [ -e "$path" ]; then
        description=$(stat -c '%F' -- "$path")
    else
        description=missing
    fi
    printf "FAIL release entry %s: expected symbolic link to '%s', found %s\n" "$path" "$expected" "$description" >&2
    return 1
}

links_ok=0
require_release_link examples/state-transport.ail state-transport/src/main.ail || links_ok=1
require_release_link stdlib/tests/fixtures/directory/sub/back .. || links_ok=1
[ "$links_ok" -eq 0 ]
printf '%s\n' 'PASS both release symlinks and their targets'
{
    uname -srvmo
    cat /etc/os-release
    python3 --version
    cc --version | head -n 1
    if command -v rpm >/dev/null 2>&1; then
        rpm -q glibc libcurl openssl-libs sqlite-libs tzdata zlib-ng-compat libicu pcre2 gtk3 libffi bubblewrap || true
    fi
} > "$evidence/environment.txt"

sh bootstrap/build.sh target/release-bootstrap > "$evidence/bootstrap.log" 2>&1
cp target/release-bootstrap/sources.sha256 "$evidence/compiler-sources.sha256"
printf '%s\n' 'PASS stage2 and stage3 are identical'

full=0
AILANG_STDLIB_REPORT="$evidence/references" sh native/check-all.sh --require-live > "$evidence/full.log" 2>&1 || full=$?
if [ "$full" -eq 0 ]; then printf '%s\n' 'PASS full Linux suite';
else printf 'FAIL full Linux suite (%s)\n' "$full" >&2; tail -n 24 "$evidence/full.log" >&2; fi

if [ ! -x target/native/ailangc ]; then
    printf '%s\n' 'BLOCKED reference matrix because the compiler failed to install' >&2
    exit 2
fi
sha256sum bootstrap/seed/ailangc-linux-x86_64 target/native/ailangc stdlib/tests/fixtures/tzif/warsaw-2026b.tzif \
    > "$evidence/toolchain-and-data.sha256"
cmp target/release-bootstrap/stage3/ailangc target/native/ailangc
if [ "$full" -ne 0 ]; then
    sh native/check-stdlib-references.sh "$evidence/references" || true
    exit "$full"
fi
sh native/check-installed-stdlib.sh > "$evidence/installed-sdk.log" 2>&1
cat "$evidence/installed-sdk.log"
cat "$evidence/references/summary.txt"
