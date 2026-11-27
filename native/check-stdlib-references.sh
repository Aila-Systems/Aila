#!/bin/sh
set -eu
if [ "$#" -ne 1 ]; then
    printf '%s\n' 'usage: sh native/check-stdlib-references.sh EVIDENCE_DIRECTORY' >&2
    exit 2
fi
evidence=$(realpath -m "$1")
mkdir -p "$evidence"
cd "$(dirname "$0")/.."
printf 'reference\tpackage\tstatus\tdebug\trelease\tcommand\tdependencies\n' > "$evidence/results.tsv"
passed=0

profile_result() {
    if grep -Fxq "$(printf '%s\tPASS' "$1")" "$2"; then
        printf 'PASS'
    elif ! grep -Fxq "$(printf '%s\tSTART' "$1")" "$2"; then
        printf 'NOT_RUN'
    elif [ "$3" -eq 77 ]; then
        printf 'BLOCKED'
    else
        printf 'FAIL'
    fi
}

run_reference() {
    number=$1
    package=$2
    dependencies=$3
    manifest=examples/$package/ailang.toml
    script=examples/$package/check.sh
    log=$evidence/$number-$package.log
    profiles=$evidence/$number-$package.profiles.tsv
    : > "$profiles"
    status=0
    if [ ! -f "$manifest" ] || [ ! -f "$script" ]; then
        printf '%s\n' 'Required package or test script is absent from the release.' > "$log"
        status=77
        result=BLOCKED
    else
        AILANG_REFERENCE_PROFILES="$profiles" sh "$script" > "$log" 2>&1 || status=$?
        if [ "$status" -eq 77 ]; then result=BLOCKED
        elif [ "$status" -ne 0 ]; then result=FAIL
        else result=PASS; fi
    fi
    debug=$(profile_result debug "$profiles" "$status")
    release=$(profile_result release "$profiles" "$status")
    if [ "$result" = PASS ]; then
        if [ "$debug" != PASS ] || [ "$release" != PASS ]; then
            printf '%s\n' 'The check completed without reporting success for both profiles.' >> "$log"
            result=FAIL
        elif ! grep -Eq '^[[:space:]]*mode[[:space:]]*=[[:space:]]*"safe"[[:space:]]*$' "$manifest"; then
            result='RAW ONLY'
        else
            passed=$((passed + 1))
        fi
    fi
    printf '%s\t%s\t%s\t%s\t%s\tsh %s\t%s\n' \
        "$number" "$package" "$result" "$debug" "$release" "$script" "$dependencies" >> "$evidence/results.tsv"
    printf '%s %s %s\n' "$result" "$number" "$package"
    if [ "$result" != PASS ]; then cat "$log"; fi
}

run_reference 01 log-frequency 'std/bytes, Python 3'
run_reference 02 tree-search 'std/bytes, Linux directory syscalls'
run_reference 03 csv-json 'std/bytes, Linux renameat, Python 3, 64 MiB address space'
run_reference 04 calendar-reminders 'std/bytes, IANA tzdata 2026b fixture'
run_reference 05 https-download 'std/bytes, named HTTPS FFI provider, libffi, libcurl, OpenSSL, Python 3, loopback'
run_reference 06 sqlite-http 'std/socket, named SQLite FFI provider, libffi, sqlite3, Python 3, loopback'
run_reference 07 job-queue 'Linux clone, shared memory and futex'
run_reference 08 child-capture 'std/command, Linux process and pipe syscalls, Python 3, procfs'
run_reference 09 invoice-reconcile 'AILang SDK'
run_reference 10 observable-map 'AILTR v1, Python 3'
printf '%s/10 PASS\n' "$passed" | tee "$evidence/summary.txt"
[ "$passed" -ge 9 ]
