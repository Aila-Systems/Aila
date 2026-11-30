#!/usr/bin/env python3
import argparse
import hashlib
import json
import platform
import resource
import shutil
import subprocess
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path


BUDGET = 64 * 1024 * 1024
# Admitted payload, token, row, schema and input allocations in main.aila
# fit inside this per-process allowance, including simultaneous row copies.
WORKER_BUFFER_BOUND = 32 * 1024


def prepare(path, start, end, seed, expected):
    with path.open("wb") as source:
        source.write(b"sensor,sequence,raw\n")
        for index in range(start, end):
            key = index % 1000
            value = ((index * 1103515245 + seed) >> 8) & 65535
            source.write(f"T{key},{index},{value}\n".encode("ascii"))
            expected.update(f'{{"sensor":"T{key}","raw":{value}}}\n'.encode("ascii"))


def read_rss(pid):
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
    except FileNotFoundError:
        pass
    return 0


def cpu_model():
    for line in Path("/proc/cpuinfo").read_text().splitlines():
        if line.startswith("model name"):
            return line.split(":", 1)[1].strip()
    return platform.machine()


def sha256(path):
    with path.open("rb") as content:
        return hashlib.file_digest(content, "sha256").hexdigest()


def measure(program, compiler, size, seed, workers, directory):
    if not 1 <= workers <= size or workers * WORKER_BUFFER_BOUND > BUDGET:
        raise ValueError("the configured workers exceed the logical buffer budget")
    if shutil.disk_usage(directory.parent).free < size * 96:
        raise ValueError("insufficient free space for the independent file inputs and outputs")
    directory.mkdir()
    expected = hashlib.sha256()
    files = []
    for index in range(workers):
        source = directory / f"part-{index:03}.csv"
        target = directory / f"part-{index:03}.jsonl"
        prepare(source, size * index // workers, size * (index + 1) // workers, seed, expected)
        files.append((source, target))
    input_bytes = sum(source.stat().st_size for source, _ in files)
    start = time.monotonic()
    peak_sum_rss = 0
    with ExitStack() as log_files:
        jobs = []
        try:
            for source, target in files:
                log = log_files.enter_context(target.with_suffix(".log").open("w+b"))
                job = subprocess.Popen(["nice", "-n", "10", program, source, target], stderr=log)
                jobs.append((job, log))
            while any(job.poll() is None for job, _ in jobs):
                peak_sum_rss = max(peak_sum_rss, sum(read_rss(job.pid) for job, _ in jobs))
                time.sleep(0.25)
            for job, log in jobs:
                if job.returncode:
                    log.seek(0)
                    raise RuntimeError(log.read().decode("utf-8", "replace"))
        finally:
            for job, _ in jobs:
                if job.poll() is None:
                    job.terminate()
            for job, _ in jobs:
                job.wait()
    elapsed = time.monotonic() - start
    output_bytes = sum(target.stat().st_size for _, target in files)
    actual = hashlib.sha256()
    for _, target in files:
        with target.open("rb") as output:
            while block := output.read(1 << 20):
                actual.update(block)
    if actual.digest() != expected.digest():
        raise AssertionError("file output differs from the independent projection")
    return {
        "rows": size,
        "seed": seed,
        "workers": workers,
        "input_bytes": input_bytes,
        "output_bytes": output_bytes,
        "output_sha256": actual.hexdigest(),
        "seconds": elapsed,
        "rows_per_second": size / elapsed,
        "input_mib_per_second": input_bytes / ((1 << 20) * elapsed),
        "declared_buffer_limit_bytes": BUDGET,
        "admitted_buffer_bound_bytes": workers * WORKER_BUFFER_BOUND,
        "largest_child_peak_rss_bytes": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024,
        "sampled_sum_rss_bytes": peak_sum_rss,
        "compiler_sha256": sha256(compiler),
        "program_sha256": sha256(program),
        "os": platform.platform(),
        "cpu": cpu_model(),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("program", type=Path)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--rows", required=True, type=int)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--scratch", type=Path, default=Path("target"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="dataframe-measure-", dir=args.scratch) as temporary:
        result = measure(args.program.resolve(), args.compiler.resolve(), args.rows, args.seed,
                         args.workers, Path(temporary) / "data")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
