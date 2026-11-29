#!/usr/bin/env python3
"""Audit two independent runtime benchmark series and report matrix acceptance."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from statistics import mean, median

from measure import CASES, MAXIMUM_PAIRED_RATIO, case_arguments, expected_pair, verify_pair


def verify_case(name, row, minimum):
    case = CASES[name]
    inputs = row["input"]
    if inputs["kernel"] != case.kernel or inputs["size"] != case.size or row["build_group"] != case.group:
        raise ValueError(f"{name}: inputs do not match the declared matrix")
    iterations, seed = inputs["iterations"], inputs["seed"]
    if (iterations < 1 or not 0 <= seed <= 65535
            or row["operations"] != iterations * case.operations_per_iteration):
        raise ValueError(f"{name}: invalid work count or seed")
    input_hash = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    if row["input_sha256"] != input_hash:
        raise ValueError(f"{name}: input hash mismatch")
    expected = tuple(row[f"expected_{key}"] for key in ("digest", "warmup_digest", "input_digest"))
    oracle = expected_pair(case, iterations, seed)
    if oracle is not None and expected != oracle:
        raise ValueError(f"{name}: recorded digests differ from the independent oracle")

    times = []
    for index, sample in enumerate(row["samples"]):
        order = ["rust", "ailang"] if index % 2 else ["ailang", "rust"]
        if sample["order"] != order:
            raise ValueError(f"{name}: the two engines must alternate order")
        pair = sample["samples"]
        verify_pair(name, pair, expected)
        for engine, run in pair.items():
            if run["command"][1:] != case_arguments(engine, case, iterations, seed):
                raise ValueError(f"{name}: the recorded command uses different inputs")
        times.append((pair["ailang"]["elapsed_ns"], pair["rust"]["elapsed_ns"]))
    if not times or any(min(pair) < 0 for pair in times):
        raise ValueError(f"{name}: missing samples or negative elapsed time")
    shortest = min(map(min, times))
    ratios = [ailang / rust for ailang, rust in times] if shortest > 0 else []
    ratio = median(ratios) if ratios else None
    status = "INCONCLUSIVE"
    if shortest >= minimum:
        status = "WITHIN" if ratio <= MAXIMUM_PAIRED_RATIO else "OVER"
    if row["status"] != status or row["paired_ratios"] != ratios or row["median_paired_ratio"] != ratio:
        raise ValueError(f"{name}: status or ratios do not match the timing samples")
    return {"status": status, "ratio": ratio, "input": inputs, "pairs": len(times)}


def read_series(paths, host, artifacts):
    cases = {}
    for path in paths:
        report = json.loads(path.read_text())
        recorded_host = {key: report[key] for key in ("platform", "cpu_model", "cpu")}
        if not host:
            host.update(recorded_host)
        if recorded_host != host or report["maximum_paired_ratio"] != MAXIMUM_PAIRED_RATIO:
            raise ValueError(f"{path}: reports must use the same host, CPU and parity threshold")
        minimum = report["minimum_elapsed_ns"]
        if minimum <= 0:
            raise ValueError(f"{path}: invalid minimum sample duration")
        for name, row in report["cases"].items():
            case = verify_case(name, row, minimum)
            group = CASES[name].group
            key = "builds" if group == "runtime" else f"{group}_builds"
            fingerprint = {
                engine: {field: report[key][engine][field] for field in ("compiler_sha256", "binary_sha256")}
                for engine in ("ailang", "rust")
            }
            if fingerprint != artifacts.setdefault(group, fingerprint):
                raise ValueError(f"{path}: compiler or binary changed within the {group} runs")
            cases[name] = {**case, "source": str(path), "minimum_elapsed_ns": minimum}
    return cases


def combine(first, second):
    if first is None or second is None:
        status = "NOT_RUN"
    elif first["status"] != second["status"]:
        status = "INCONCLUSIVE"
    else:
        status = first["status"]
    average = None
    if first and second and all(row["status"] != "INCONCLUSIVE" for row in (first, second)):
        average = mean((first["ratio"], second["ratio"]))
    return {"status": status, "average_ratio": average, "first": first, "second": second}


def compare_baseline(path, host, cases):
    reference = json.loads(path.read_text())
    if reference["host"] != host:
        raise ValueError("the baseline must use the same host and pinned CPU")
    changes = {}
    for name, after in cases.items():
        before = reference["cases"].get(name)
        if before and before["average_ratio"] and after["average_ratio"]:
            changes[name] = {
                "relative_change": after["average_ratio"] / before["average_ratio"],
                "before": before["status"],
                "after": after["status"],
            }
    return {"source": str(path), "cases": changes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first", type=Path, action="append", required=True)
    parser.add_argument("--second", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    try:
        if {path.resolve() for path in args.first} & {path.resolve() for path in args.second}:
            raise ValueError("the two series cannot share a report")
        host, artifacts = {}, {}
        first = read_series(args.first, host, artifacts)
        second = read_series(args.second, host, artifacts)
        for engine in ("ailang", "rust"):
            if len({group[engine]["compiler_sha256"] for group in artifacts.values()}) > 1:
                raise ValueError(f"{engine}: compiler changed between benchmark groups")
        cases = {name: combine(first.get(name), second.get(name)) for name in CASES}
        counts = Counter(row["status"] for row in cases.values())
        ratios = [row["average_ratio"] for row in cases.values() if row["average_ratio"] is not None]
        report = {
            "maximum_paired_ratio": MAXIMUM_PAIRED_RATIO,
            "host": host,
            "artifacts": artifacts,
            "counts": dict(counts),
            "mean_ratio": mean(ratios) if ratios else None,
            "median_ratio": median(ratios) if ratios else None,
            "cases": cases,
        }
        if args.baseline:
            report["baseline"] = compare_baseline(args.baseline, host, cases)
        with args.output.open("x") as output:
            json.dump(report, output, indent=2)
            output.write("\n")
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
        parser.error(str(error))
    print(", ".join(f"{state} {counts[state]}" for state in ("WITHIN", "OVER", "INCONCLUSIVE", "NOT_RUN")))
    return int(counts["WITHIN"] != len(CASES))


if __name__ == "__main__":
    raise SystemExit(main())
