#!/usr/bin/env python3
"""Exercise the full catalog in one process and sample it between lifetimes."""

import argparse
import json
import math
import os
from pathlib import Path
import select
import statistics
import subprocess
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]


def next_cycle(process, log):
    process.stdin.write(b"\n")
    pending = b""
    deadline = time.monotonic() + 15
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([process.stdout], [], [], remaining)[0]:
            raise RuntimeError("Timed out waiting for the catalog lifetime to finish")
        block = os.read(process.stdout.fileno(), 4096)
        if not block:
            raise RuntimeError("The catalog exited during a lifetime")
        log.write(block)
        pending += block
        while b"\n" in pending:
            line, pending = pending.split(b"\n", 1)
            if line.startswith(b"LIFECYCLE "):
                elapsed, input_latency, listeners, closed = map(int, line.split()[1:])
                return {
                    "lifetime_ms": elapsed,
                    "table_end_to_frame_ms": input_latency,
                    "listeners_open": listeners,
                    "listeners_closed": closed,
                }


def resources(pid):
    proc = Path(f"/proc/{pid}")
    memory = {}
    for line in (proc / "smaps_rollup").read_text().splitlines():
        key, _, value = line.partition(":")
        if key in ("Rss", "Pss", "Anonymous", "Private_Dirty"):
            memory[f"{key.lower()}_kib"] = int(value.split()[0])
    if len(memory) != 4:
        raise RuntimeError("The process memory sample is incomplete")
    memory["fds"] = len(list((proc / "fd").iterdir()))
    return memory


def exercise(program, work, warmup, cycles):
    environment = os.environ.copy()
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET"):
        environment.pop(name, None)
    rows = []
    with (work / "catalog.out").open("wb") as output, (work / "catalog.err").open("wb") as error:
        process = subprocess.Popen([program, "--check-lifecycle"], cwd=ROOT, env=environment,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=error, bufsize=0)
        try:
            for index in range(warmup + cycles):
                row = next_cycle(process, output)
                row.update(resources(process.pid), cycle=index + 1, warmup=index < warmup)
                rows.append(row)
            process.stdin.close()
            if process.wait(timeout=8) != 0:
                raise RuntimeError("The catalog failed to exit after the final lifetime")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=8)
            process.stdin.close()
            process.stdout.close()
            (work / "samples.json").write_text(json.dumps(rows, indent=2) + "\n")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cycles", type=int, default=5)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--max-private-growth-kib", type=int,
                        help="Fail if Private_Dirty grows above this limit after warmup")
    args = parser.parse_args()
    if args.warmup < 1 or args.cycles < 1:
        parser.error("--cycles and --warmup must be positive")
    if args.max_private_growth_kib is not None and args.max_private_growth_kib < 0:
        parser.error("--max-private-growth-kib must be non-negative")

    parent = ROOT / "target/aila-ui-work"
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="lifecycle.", dir=parent))
    print(f"Aila UI lifecycle evidence: {work}", flush=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    source = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True)
    (work / "source.txt").write_text(revision + "\n" + source)
    with (work / "build.log").open("wb") as log:
        subprocess.run(["native/aila", "build", "--manifest-path", "examples/aila-ui-demo/aila.toml",
                        "--release", "--target-dir", work / "build"], cwd=ROOT, stdout=log,
                       stderr=subprocess.STDOUT, check=True, timeout=180)
    rows = exercise(work / "build/release/aila-ui-demo", work, args.warmup, args.cycles)
    baseline = rows[args.warmup - 1]
    measured = rows[args.warmup:]
    if baseline["listeners_open"] == 0 or any(row["listeners_closed"] != 0 for row in rows):
        raise RuntimeError("The catalog did not mount and release its listeners")
    for key in ("listeners_open", "fds"):
        if any(row[key] != baseline[key] for row in measured):
            raise RuntimeError(f"{key} did not return to its warmed count {baseline[key]}")

    latencies = sorted(row["table_end_to_frame_ms"] for row in measured)
    p95 = latencies[math.ceil(0.95 * len(latencies)) - 1]
    print(f"PASS headless catalog actions and listener/descriptor checks at 100%, "
          f"{args.warmup} warmup and {args.cycles} measured lifetimes")
    print(f"Table End to frame: median {statistics.median(latencies):g} ms, p95 {p95} ms")
    print(f"Listeners: {baseline['listeners_open']} while open, 0 after close. Descriptors: {baseline['fds']}")
    for key in ("rss_kib", "pss_kib", "anonymous_kib", "private_dirty_kib"):
        peak = max(row[key] for row in measured)
        print(f"{key}: warmed {baseline[key]}, final {measured[-1][key]}, peak {peak}")
    if args.max_private_growth_kib is not None:
        peak = max(row["private_dirty_kib"] for row in measured)
        growth = max(0, peak - baseline["private_dirty_kib"])
        if growth > args.max_private_growth_kib:
            raise SystemExit(f"Private_Dirty grew {growth} KiB after warmup. Limit {args.max_private_growth_kib} KiB")
        print(f"PASS Private_Dirty peak growth {growth} KiB, limit {args.max_private_growth_kib} KiB")


if __name__ == "__main__":
    main()
