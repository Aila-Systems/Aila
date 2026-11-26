#!/bin/sh
set -eu
if [ "$#" -ne 2 ]; then
    printf '%s\n' 'usage: sh native/check-oop-release.sh RELEASE_ZIP EVIDENCE_DIRECTORY' >&2
    exit 2
fi
archive=$(realpath "$1")
evidence=$(realpath -m "$2")
mkdir -p "$evidence"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
unset AILANGC AILANGBUILD AILANGFMT

(cd "$(dirname "$archive")" && sha256sum -- "$(basename "$archive")") > "$evidence/archive.sha256"
for profile in bootstrap full headless; do
    mkdir "$work/$profile"
    unzip -q "$archive" -d "$work/$profile"
    test ! -e "$work/$profile/target"
    test -L "$work/$profile/examples/state-transport.ail"
done

cd "$work/bootstrap"
python3 native/oop-inventory.py --require-reviewed > "$evidence/inventory.tsv"
gzip -dc bootstrap/transition/legacy-seed.gz > "$work/legacy-seed"
chmod 0755 "$work/legacy-seed"
sh bootstrap/build.sh target/legacy-bootstrap "$work/legacy-seed" > "$evidence/legacy-bootstrap.log" 2>&1
cmp bootstrap/seed/ailangc-linux-x86_64 target/legacy-bootstrap/stage3/ailangc
printf '%s\n' 'PASS historical seed and transition chain'

/usr/bin/time -o "$evidence/self.txt" -f 'Elapsed_s: %e\nPeak_RSS_KiB: %M\nExit: %x' \
    sh bootstrap/build.sh target/measure > "$evidence/current-bootstrap.log" 2>&1
cmp bootstrap/seed/ailangc-linux-x86_64 target/measure/stage3/ailangc
printf '%s\n' 'PASS current seed and cold self-build'

(cd "$work/headless" && sh native/check-headless.sh) > "$evidence/headless.log" 2>&1
printf '%s\n' 'PASS headless checks'
cd "$work/full"
sh native/check-all.sh --require-live > "$evidence/full.log" 2>&1
printf '%s\n' 'PASS full Linux checks in debug and release'

actual=$evidence/baseline
sh native/capture-oop-baseline.sh "$actual" > "$evidence/capture.log" 2>&1
for expected in tech_doc/oop-baseline/*; do
    case "$expected" in
        *.stdout|*.stderr|*.status|*.explain|*.properties|*.contracts|*.reads|*.alias|*.sha256)
            cmp "$expected" "$actual/${expected##*/}" ;;
    esac
done
printf '%s\n' 'PASS outputs, diagnostics, contracts, aliases and trace hashes'
