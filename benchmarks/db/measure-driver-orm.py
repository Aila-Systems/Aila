#!/usr/bin/env python3
"""Pair the direct SQLite driver and ORM on the same fixtures, compiler and CPU."""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
from statistics import median
import subprocess
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path(__file__).with_name("sqlite-driver-orm.aila")
DRIVER = ROOT / "packages/db-sqlite/native/sqlite.c"
ITEMS = [(i, i * 3) for i in range(1, 513)]
ORDERS = [(i * 2 + order, i, 100 + 7 * i + order) for i, _ in ITEMS for order in range(2)]
VARIANTS = ("direct", "orm")
# The guess is used to measure throughput before choosing a common iteration count.
SCENARIOS = {
    "prepared": (500, 32, 1, 1),
    "point": (250, 32, 1, 384),
    "scan": (4, 2, 1, sum(value for _, value in ITEMS)),
    "batch": (60, 6, 16, 16),
    "relations": (20, 6, 2, sum(value for item, value in ITEMS if 9 <= item <= 24)
                  + sum(cents for _, item, cents in ORDERS if 9 <= item <= 24)),
}
FORMATS = {
    "prepared": "one bound update by key",
    "point": "one row with two i64 columns",
    "scan": "512 ordered rows with two i64 columns",
    "batch": "16 bound updates in one transaction",
    "relations": "16 ordered roots with two i64 columns and 32 children with three i64 columns",
}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fixture(path):
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, value INTEGER NOT NULL)")
        db.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items, cents INTEGER NOT NULL)")
        db.execute("CREATE INDEX item_orders ON orders (item_id, id)")
        db.executemany("INSERT INTO items VALUES (?, ?)", ITEMS)
        db.executemany("INSERT INTO orders VALUES (?, ?, ?)", ORDERS)
        db.commit()


def build(compiler, output):
    target = ROOT / "target"
    target.mkdir(exist_ok=True)
    env = dict(os.environ, AILAC=str(compiler))
    with TemporaryDirectory(prefix="sqlite-driver-orm.", dir=target) as stage, (output / "build.log").open("w") as log:
        workspace = Path(stage)
        library = workspace / "libaila-sqlite.so"
        commands = [
            ["sh", "stdlib/native/build-ffi.sh", str(DRIVER), str(library), "c"],
            ["sh", "packages/db-native/contract/stage.sh", "sqlite", str(library), stage, str(SOURCE), "orm", "driver-orm"],
            ["native/aila", "build", "--release", "--manifest-path", str(workspace / "aila.toml"),
             "--target-dir", str(output / "build")],
        ]
        for command in commands:
            subprocess.run(command, cwd=ROOT, env=env, check=True, stdout=log, stderr=log)
    return output / "build/release/driver-orm", commands


def sample(program, original, directory, scenario, variant, iterations):
    _, warmup, commands_per_iteration, checksum_per_iteration = SCENARIOS[scenario]
    directory.mkdir()
    database = directory / "benchmark.sqlite"
    shutil.copyfile(original, database)
    command = ["/usr/bin/time", "-f", "%M", "-o", "rss.txt", str(program),
               str(database), scenario, variant, str(iterations), str(warmup)]
    result = subprocess.run(command, cwd=directory, check=True, capture_output=True, text=True, timeout=120)
    elapsed, digest, statements, prepares, transactions = (int(value) for value in result.stdout.splitlines())
    expected_prepares = commands_per_iteration * iterations
    if variant == "direct":
        if scenario == "prepared":
            expected_prepares = 1
        elif scenario == "batch":
            expected_prepares = iterations
    expected = (checksum_per_iteration * iterations, commands_per_iteration * iterations, expected_prepares,
                iterations if scenario == "batch" else 1)
    actual = (digest, statements, prepares, transactions)
    if actual != expected:
        raise ValueError(f"{scenario}/{variant} produced {actual}, expected {expected}")
    with closing(sqlite3.connect(database)) as db:
        if (db.execute("SELECT id, value FROM items ORDER BY id").fetchall() != ITEMS
                or db.execute("SELECT id, item_id, cents FROM orders ORDER BY id").fetchall() != ORDERS):
            raise ValueError(f"{scenario}/{variant} did not preserve the fixture after rollback")
    return {"elapsed_ms": elapsed, "checksum": digest, "statements": statements, "prepares": prepares,
            "transactions": transactions, "peak_rss_kib": int((directory / "rss.txt").read_text()), "command": command}


def summarize(samples, iterations):
    elapsed = sorted(item["elapsed_ms"] for item in samples)
    last = samples[-1]
    return {
        "p50_us": median(elapsed) * 1000 / iterations,
        "p95_us": elapsed[(95 * len(elapsed) + 99) // 100 - 1] * 1000 / iterations,
        "peak_rss_kib": max(item["peak_rss_kib"] for item in samples),
        "statements_per_sample": last["statements"],
        "prepares_per_sample": last["prepares"],
        "transactions_per_sample": last["transactions"],
        "samples": samples,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ailac", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--repeats", type=int, default=13)
    parser.add_argument("--target-ms", type=int, default=180)
    args = parser.parse_args()
    if args.repeats < 5 or args.target_ms < 20 or args.cpu not in os.sched_getaffinity(0):
        parser.error("requires at least five pairs, a target of at least 20 ms and a CPU in the current affinity mask")
    os.sched_setaffinity(0, {args.cpu})
    output = args.output.resolve()
    output.mkdir(parents=True)
    compiler = args.ailac.resolve(strict=True)
    program, commands = build(compiler, output)
    original = output / "fixture.sqlite"
    fixture(original)
    report = {
        "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "platform": platform.platform(),
        "cpu": args.cpu,
        "cpu_model": next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                          if line.startswith("model name")),
        "compiler_sha256": sha256(compiler),
        "program_sha256": sha256(program),
        "adapter_sha256": sha256(program.resolve().with_name("libaila-db-contract.so")),
        "fixture_sha256": sha256(original),
        "source_sha256": sha256(SOURCE),
        "driver_source_sha256": sha256(DRIVER),
        "build_commands": commands,
        "sqlite": sqlite3.sqlite_version,
        "libffi": subprocess.check_output(["pkg-config", "--modversion", "libffi"], text=True).strip(),
        "pairs": args.repeats,
        "cases": {},
    }
    for scenario, (guess, warmup, _, _) in SCENARIOS.items():
        calibrated = [
            sample(program, original, output / f"{scenario}-calibration-{variant}", scenario, variant, guess)
            for variant in VARIANTS
        ]
        slowest = max(run["elapsed_ms"] for run in calibrated)
        fastest = min(run["elapsed_ms"] for run in calibrated)
        iterations = max(1, round(guess * args.target_ms / max(slowest, 1)),
                         min(round(guess * 50 / max(fastest, 1)), round(guess * 4000 / max(slowest, 1))))
        results = {variant: [] for variant in VARIANTS}
        for index in range(args.repeats):
            order = VARIANTS if index % 2 == 0 else VARIANTS[::-1]
            for variant in order:
                path = output / f"{scenario}-{index}-{variant}"
                results[variant].append(sample(program, original, path, scenario, variant, iterations))
        data = {variant: summarize(results[variant], iterations) for variant in VARIANTS}
        paired = [orm["elapsed_ms"] / direct["elapsed_ms"] for direct, orm in
                  zip(results["direct"], results["orm"], strict=True)]
        data.update(format=FORMATS[scenario], iterations=iterations, warmup=warmup,
                    median_ratio=data["orm"]["p50_us"] / data["direct"]["p50_us"],
                    paired_median_ratio=median(paired))
        report["cases"][scenario] = data
        console = {variant: {key: value for key, value in data[variant].items() if key != "samples"} for variant in VARIANTS}
        print(scenario, iterations, json.dumps(console), flush=True)
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
