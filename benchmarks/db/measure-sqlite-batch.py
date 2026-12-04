#!/usr/bin/env python3
"""Measure the existing std/sqlite batch path against a reproducible fixture."""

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


ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT / "examples/sqlite-http/native/sqlite.c"
BRIDGE_SOURCES = (
    ROOT / "packages/db-sqlite/native/sqlite.c",
    ROOT / "packages/db-sqlite/native/scopes.h",
    ROOT / "packages/db-native/native/wire.h",
    BRIDGE,
)
SOURCE = Path(__file__).with_name("sqlite-batch.aila")
CASES = {"point-read": 500, "scan": 300, "batch-update": 200}
WARMUP = 25
ROW_COUNT = 512
BASE_TOTAL = 3 * ROW_COUNT * (ROW_COUNT + 1) // 2
MANIFEST = """\
[package]
name = "sqlite-batch-measurement"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes"]

[ffi]
bridge = "toolchain"

[ffi.adapters]
sqlite = { source = "native/sqlite.c", library = "libaila-sqlite.so" }
"""


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fixture(path):
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, value INTEGER NOT NULL)")
        db.executemany("INSERT INTO items VALUES (?, ?)", ((i, i * 3) for i in range(1, ROW_COUNT + 1)))
        db.commit()


def sample(program, original, directory, mode, iterations):
    directory.mkdir()
    database = directory / "benchmark.sqlite"
    shutil.copyfile(original, database)
    command = ["/usr/bin/time", "-f", "%M", "-o", "rss.txt", str(program), mode, str(iterations), str(WARMUP)]
    result = subprocess.run(command, cwd=directory, check=True, capture_output=True, text=True, timeout=90)
    elapsed_ms, digest, warmup_digest = (int(value) for value in result.stdout.splitlines())
    expected = {"point-read": 128 * 3, "scan": BASE_TOTAL, "batch-update": 0}[mode]
    assert (digest, warmup_digest) == (expected * iterations, expected * WARMUP), (mode, result.stdout)
    with closing(sqlite3.connect(database)) as db:
        rows = db.execute("SELECT id, value FROM items ORDER BY id").fetchall()
    increment = iterations + WARMUP if mode == "batch-update" else 0
    assert rows == [(i, i * 3 + (increment if i <= 16 else 0)) for i in range(1, ROW_COUNT + 1)], mode
    return {"elapsed_ms": elapsed_ms, "rss_kib": int((directory / "rss.txt").read_text()),
            "digest": digest, "warmup_digest": warmup_digest, "command": command}


def compare_programs(program, bridge_revision, output):
    revision = subprocess.check_output(["git", "rev-parse", "--verify", bridge_revision + "^{commit}"],
                                       cwd=ROOT, text=True).strip()
    path = BRIDGE.relative_to(ROOT).as_posix()
    old_bridge = subprocess.check_output(["git", "show", f"{revision}:{path}"], cwd=ROOT)
    legacy_aila = ROOT / "stdlib/src/sqlite.aila"
    old_aila = subprocess.check_output(["git", "show", f"{revision}:stdlib/src/sqlite.aila"], cwd=ROOT)
    if old_aila != legacy_aila.read_bytes():
        raise ValueError("the baseline and current legacy Aila API sources differ")
    before = output / "baseline-program"
    shutil.copytree(program.resolve().parent, before)
    old_source = before / "baseline-sqlite.c"
    old_source.write_bytes(old_bridge)
    library = before / "libaila-sqlite.so"
    build = ["sh", str(ROOT / "stdlib/native/build-ffi.sh"), str(old_source), str(library), "c"]
    subprocess.run(build, cwd=ROOT, check=True)
    return before / program.resolve().name, {
        "revision": revision, "source_sha256": sha256(old_source), "library_sha256": sha256(library),
        "current_library_sha256": sha256(program.resolve().with_name("libaila-sqlite.so")), "build_command": build,
    }


def summarize(samples, mode, iterations):
    elapsed = sorted(item["elapsed_ms"] for item in samples)
    percentile = (95 * len(elapsed) + 99) // 100 - 1
    return {
        "iterations": iterations, "statements_per_batch": 16 if mode == "batch-update" else 1,
        "rows_per_batch": {"point-read": 1, "scan": ROW_COUNT, "batch-update": 0}[mode],
        "min_ms": elapsed[0], "p50_us_per_batch": median(elapsed) * 1000 / iterations,
        "p95_us_per_batch": elapsed[percentile] * 1000 / iterations,
        "maximum_rss_kib": max(item["rss_kib"] for item in samples), "samples": samples,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ailac", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--repeats", type=int, default=13)
    parser.add_argument("--compare-revision", help="pair each run with the legacy SQLite bridge from this revision")
    args = parser.parse_args()
    if args.repeats < 5 or args.cpu not in os.sched_getaffinity(0):
        parser.error("requires at least five repeats and a CPU in the current affinity mask")
    os.sched_setaffinity(0, {args.cpu})
    output = args.output.resolve()
    output.mkdir(parents=True)
    sdk = args.ailac.resolve(strict=True)
    layout = output / "build-input"
    workspace = layout / "examples/sqlite-http"
    (workspace / "src").mkdir(parents=True)
    (workspace / "native").mkdir()
    (workspace / "aila.toml").write_text(MANIFEST)
    shutil.copyfile(SOURCE, workspace / "src/main.aila")
    shutil.copyfile(BRIDGE, workspace / "native/sqlite.c")
    for package in ("db-native", "db-sqlite"):
        shutil.copytree(ROOT / "packages" / package / "native", layout / "packages" / package / "native")
    build = [str(ROOT / "native/aila"), "build", "--release", "--manifest-path", str(workspace / "aila.toml"),
             "--target-dir", str(output / "build")]
    with (output / "build.log").open("w") as log:
        subprocess.run(build, cwd=ROOT, env=dict(os.environ, AILAC=str(sdk)), check=True, stdout=log, stderr=log)
    program = output / "build/release/sqlite-batch-measurement"
    original = output / "fixture.sqlite"
    fixture(original)
    report = {
        "platform": platform.platform(), "cpu": args.cpu, "repeats": args.repeats,
        "cpu_model": next(row.split(":", 1)[1].strip() for row in Path("/proc/cpuinfo").read_text().splitlines()
                          if row.startswith("model name")),
        "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "compiler": str(sdk), "compiler_sha256": sha256(sdk), "program_sha256": sha256(program),
        "legacy_sqlite_sha256": sha256(ROOT / "stdlib/src/sqlite.aila"),
        "fixture_sha256": sha256(original), "source_sha256": sha256(SOURCE), "bridge_sha256": sha256(BRIDGE_SOURCES[0]),
        "bridge_sources": {str(source.relative_to(ROOT)): sha256(source) for source in BRIDGE_SOURCES},
        "sqlite_headers": subprocess.check_output(["pkg-config", "--modversion", "sqlite3"], text=True).strip(),
        "fixture_sqlite": sqlite3.sqlite_version,
        "libffi": subprocess.check_output(["pkg-config", "--modversion", "libffi"], text=True).strip(),
        "build_command": build, "warmup_batches": WARMUP, "cases": {},
    }
    programs = {"current": program}
    if args.compare_revision:
        baseline, description = compare_programs(program, args.compare_revision, output)
        programs["baseline"] = baseline
        report["baseline_bridge"] = description
    for mode, guess in CASES.items():
        calibrated = sample(program, original, output / f"{mode}-calibration", mode, guess)
        iterations = max(guess, min(50000, round(guess * 250 / max(calibrated["elapsed_ms"], 1))))
        samples = {name: [] for name in programs}
        order = list(programs)
        for index in range(args.repeats):
            for name in order:
                suffix = f"-{name}" if args.compare_revision else ""
                item = sample(programs[name], original, output / f"{mode}-{index}{suffix}", mode, iterations)
                samples[name].append(item)
            order.reverse()
        current = summarize(samples["current"], mode, iterations)
        if args.compare_revision:
            baseline = summarize(samples["baseline"], mode, iterations)
            current["baseline"] = baseline
            current["median_ratio"] = current["p50_us_per_batch"] / baseline["p50_us_per_batch"]
            ratios = [after["elapsed_ms"] / before["elapsed_ms"] for after, before in
                      zip(samples["current"], samples["baseline"], strict=True)]
            current["paired_median_ratio"] = median(ratios)
            current["paired_ratios"] = ratios
        report["cases"][mode] = current
        visible = {key: value for key, value in current.items() if key not in {"samples", "baseline", "paired_ratios"}}
        if args.compare_revision:
            visible["baseline_p50_us_per_batch"] = baseline["p50_us_per_batch"]
        print(mode, json.dumps(visible), flush=True)
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
