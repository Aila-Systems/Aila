#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=$PWD
compiler=$(realpath "${1:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

mkdir -p "$work/group/src"
manifest=$work/group/aila.toml
cat > "$manifest" <<'TOML'
[package]
name = "checked-group"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/bytes", "std/socket"]
TOML
cp tests/native/task-group.aila "$work/group/src/main.aila"
printf '%s\n' 'group resource fixture' > "$work/group/fixture"
for profile in debug release; do
    flag=
    if [ "$profile" = release ]; then flag=--release; fi
    AILAC="$compiler" "$project/native/aila" build ${flag:+"$flag"} --manifest-path "$manifest"
    python3 - "$work/group" "$profile" <<'PY'
from pathlib import Path
import os
import select
import subprocess
import sys
import time

directory, profile = sys.argv[1:]
expected_stdout = b"joined file\njoined socket\njoined buffer\njoined bytes\njoined number\n"
with subprocess.Popen([f"./target/{profile}/checked-group"], cwd=directory, stdin=subprocess.PIPE,
                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
    def marker(expected):
        assert select.select([child.stderr], [], [], 10)[0], (expected, child.poll())
        assert child.stderr.readline() == expected, (expected, child.poll())

    def signal():
        child.stdin.write(b"+")
        child.stdin.flush()

    def descriptors():
        return {entry.name: os.readlink(entry) for entry in Path(f"/proc/{child.pid}/fd").iterdir()}

    try:
        marker(b"before group\n")
        original = descriptors()
        signal()
        marker(b"members live\n")
        alive = descriptors()
        extra = [target for fd, target in alive.items() if fd not in original]
        assert len(extra) == 2 and any(target.endswith("/fixture") for target in extra), alive
        assert any(target.startswith("socket:") for target in extra), alive
        signal()
        marker(b"last member waits\n")
        assert child.poll() is None
        signal()
        marker(b"after group\n")
        assert descriptors() == original, (original, descriptors())
        threads = Path(f"/proc/{child.pid}/task")
        # The kernel can clear a worker's join word just before removing its
        # entry from /proc. The process stays stopped at the marker meanwhile.
        deadline = time.monotonic() + 2
        while len(list(threads.iterdir())) != 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(list(threads.iterdir())) == 1
        signal()
        output, errors = child.communicate(timeout=10)
        assert child.returncode == 0 and output == expected_stdout and not errors, (child.returncode, output, errors)
    finally:
        if child.poll() is None:
            child.kill()
PY
done

"$compiler" --safe --release tests/native/task-byte-literals.aila -o "$work/task-byte-literals"
timeout 10 "$work/task-byte-literals"

reject() {
    diagnostic=$1
    cat > "$work/wrong.aila"
    status=0
    "$compiler" --safe "$work/wrong.aila" -o "$work/rejected" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    [ ! -e "$work/rejected" ]
    grep -Fq "$diagnostic" "$work/error"
}

reject 'TASK006 join all expects one to eight lexical arguments' <<'AILA'
join all();
AILA

reject 'at most 8 arguments or parameters are supported' <<'AILA'
join all(give a, give b, give c, give d, give e, give f, give g, give h, give i);
AILA

reject 'TASK006 join all expects one to eight lexical arguments' <<'AILA'
const buffer = Buffer.bytes(1);
join all(give buffer);
AILA

reject 'TASK006 join all expects one to eight lexical arguments' <<'AILA'
function work() { return 1; }
match spawn work() {
    Started(task) { join all(use task); }
    NotStarted(error) { throw error; }
}
AILA

reject 'OWN007 resource is not live on every path' <<'AILA'
function work() { return 1; }
match spawn work() {
    Started(task) { join all(give task, give task); }
    NotStarted(error) { throw error; }
}
AILA

reject 'OWN007 resource is not live on every path' <<'AILA'
function work() { return 1; }
match spawn work() {
    Started(task) { join all(give task); join(give task); }
    NotStarted(error) { throw error; }
}
AILA

printf '%s\n' 'PASS task groups: ordered failures, every worker joined, typed results closed and duplicate moves rejected'
