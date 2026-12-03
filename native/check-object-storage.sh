#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

printf 'object file\n' > "$work/fixture"
for profile in debug release; do
    set --
    if [ "$profile" = release ]; then set -- --release; fi
    "$compiler" "$@" tests/native/object-storage.aila -o "$work/test"
    python3 - "$work" "$profile" <<'PY'
from pathlib import Path
import select
import subprocess
import sys

for label, arguments, batch_size in (("nested objects", [], 10000), ("task transfers", ["transfers"], 3000)):
    with subprocess.Popen(["./test", *arguments], cwd=sys.argv[1], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as process:
        proc = Path(f"/proc/{process.pid}")
        print(f"{sys.argv[2]} {label}: cycles, open descriptors, RSS KiB")
        try:
            for index, event in enumerate(["held", "warm", *(["batch"] * 5)]):
                assert select.select([process.stderr], [], [], 20)[0], process.poll()
                assert process.stderr.readline().strip() == event
                descriptors = len(list((proc / "fd").iterdir()))
                stat = dict(line.split(":", 1) for line in (proc / "status").read_text().splitlines())
                rss = int(stat["VmRSS"].split()[0])
                if event == "held":
                    held_descriptors = descriptors
                elif event == "warm":
                    assert descriptors == held_descriptors - 1
                    warm_descriptors, warm_rss = descriptors, rss
                else:
                    assert descriptors == warm_descriptors
                    assert rss <= warm_rss + 512, (warm_rss, rss)
                print(max(0, index - 1) * batch_size, descriptors, rss)
                process.stdin.write("+")
                process.stdin.flush()
            output, errors = process.communicate(timeout=20)
            assert process.returncode == 0 and not errors, (process.returncode, errors)
            assert output == "object cleanup and reuse ok\n"
        finally:
            if process.poll() is None:
                process.kill()
PY
done
