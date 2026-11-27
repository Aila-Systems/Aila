#!/usr/bin/env python3
import argparse
import json
import platform
import resource
import subprocess
import time
from pathlib import Path

from measure import cpu_model, read_rss, sha256


def reference_expectation(first, rows, seed):
    known, total = 0, 0
    for offset in range(first, first + rows, 1000):
        for key in range(10):
            raw = (((offset + key) * 1103515245 + seed) >> 8) & 65535
            known += 1
            total += raw * 36
    return {
        "first_row": first, "rows": rows, "seed": seed,
        "known": known, "pending": rows - known,
        "candidates": known, "recalculated": known, "changed": known,
        "known_value_sum": total,
    }


def parse_metrics(output):
    return {key: int(value) for key, value in (line.split("\t") for line in output.splitlines())}


def measure_references(program, rows, seed, workers):
    if rows % 1000 or not 1 <= workers <= rows // 1000:
        raise ValueError("partition sizes must be positive multiples of a thousand")
    jobs = []
    peak_sum_rss = 0
    start = time.monotonic()
    try:
        for worker in range(workers):
            first = (rows // 1000 * worker // workers) * 1000
            end = (rows // 1000 * (worker + 1) // workers) * 1000
            command = [program, "references", str(end - first), str(seed), str(first)]
            process = subprocess.Popen(["nice", "-n", "10", *command], text=True, stdout=subprocess.PIPE)
            jobs.append((process, first, end))
        while any(process.poll() is None for process, _, _ in jobs):
            peak_sum_rss = max(peak_sum_rss, sum(read_rss(process.pid) for process, _, _ in jobs))
            time.sleep(0.25)
        elapsed = time.monotonic() - start
        parts = []
        for process, first, end in jobs:
            output, _ = process.communicate()
            if process.returncode:
                raise subprocess.CalledProcessError(process.returncode, process.args, output)
            metrics = parse_metrics(output)
            independent = reference_expectation(first, end - first, seed)
            if any(metrics[key] != value for key, value in independent.items()):
                raise AssertionError("indexed output differs from independent full recomputation")
            parts.append(metrics)
    finally:
        for process, _, _ in jobs:
            if process.poll() is None:
                process.terminate()
            process.stdout.close()
            process.wait()
    total = {key: sum(part[key] for part in parts) for key in
             ("rows", "candidates", "recalculated", "changed", "known", "pending", "known_value_sum")}
    for phase in ("index_build_ms", "indexed_update_ms", "full_pass_ms"):
        total[f"slowest_worker_{phase}"] = max(part[phase] for part in parts)
    return {**total, "seed": seed, "workers": workers, "wall_seconds": elapsed, "sampled_sum_rss_bytes": peak_sum_rss}


def measure_frames(program, count):
    completed = subprocess.run(["nice", "-n", "10", program, "frames", str(count)],
                               check=True, text=True, stdout=subprocess.PIPE)
    result = parse_metrics(completed.stdout)
    if result["frames"] != count or result["frame_bytes"] != 18:
        raise AssertionError("the benchmark must verify the full published frame")
    for operation in ("decode", "encode"):
        result[f"{operation}_frames_per_second"] = count * 1000 / result[f"{operation}_ms"]
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("program", type=Path)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("mode", choices=("references", "frames"))
    parser.add_argument("count", type=int)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    program = args.program.resolve()
    if args.mode == "references":
        result = measure_references(program, args.count, args.seed, args.workers)
    else:
        result = measure_frames(program, args.count)
    result.update(
        largest_child_peak_rss_bytes=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024,
        compiler_sha256=sha256(args.compiler),
        program_sha256=sha256(program),
        os=platform.platform(),
        cpu=cpu_model(),
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
