#!/usr/bin/env python3
"""Audit two independent runtime benchmark series and report matrix acceptance."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from statistics import mean, median

from measure import (
    CASES, MAXIMUM_PAIRED_RATIO, MINIMUM_AILA_PAIRS, case_arguments, expected_pair, pair_order,
    timing_status, verify_pair,
)


def verify_case(name, row, minimum, baseline_engine):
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
        if sample["order"] != list(pair_order(index, baseline_engine)):
            raise ValueError(f"{name}: the two engines must alternate order")
        pair = sample["samples"]
        verify_pair(name, pair, expected, baseline_engine)
        for engine, run in pair.items():
            if run["command"][1:] != case_arguments(engine, case, iterations, seed):
                raise ValueError(f"{name}: the recorded command uses different inputs")
        times.append((pair["aila"]["elapsed_ns"], pair[baseline_engine]["elapsed_ns"]))
    minimum_pairs = MINIMUM_AILA_PAIRS if baseline_engine == "reference" else 1
    if len(times) < minimum_pairs or any(min(pair) < 0 for pair in times):
        raise ValueError(f"{name}: missing samples or negative elapsed time")
    shortest = min(map(min, times))
    ratios = [aila / baseline for aila, baseline in times] if shortest > 0 else []
    ratio = median(ratios) if ratios else None
    status, reason = timing_status(shortest, minimum, ratios, baseline_engine)
    if row["status"] != status or row["paired_ratios"] != ratios or row["median_paired_ratio"] != ratio:
        raise ValueError(f"{name}: status or ratios do not match the timing samples")
    return {"status": status, "reason": reason, "ratio": ratio, "input": inputs, "pairs": len(times)}


def read_series(paths, host, artifacts, configuration):
    cases = {}
    for path in paths:
        report = json.loads(path.read_text())
        recorded_host = {key: report[key] for key in ("platform", "cpu_model", "cpu")}
        if not host:
            host.update(recorded_host)
        if recorded_host != host or report["maximum_paired_ratio"] != MAXIMUM_PAIRED_RATIO:
            raise ValueError(f"{path}: reports must use the same host, CPU and parity threshold")
        baseline_engine = report.get("baseline_engine", "rust")
        recorded_configuration = {
            "baseline_engine": baseline_engine,
            "reference_revision": report.get("reference_revision"),
            "ailac_revision": report.get("ailac_revision"),
        }
        if not configuration:
            configuration.update(recorded_configuration)
        if configuration != recorded_configuration or baseline_engine not in ("rust", "reference"):
            raise ValueError(f"{path}: reports must use the same comparison and compiler revisions")
        minimum = report["minimum_elapsed_ns"]
        if minimum <= 0:
            raise ValueError(f"{path}: invalid minimum sample duration")
        for name, row in report["cases"].items():
            group = CASES[name].group
            if baseline_engine == "reference" and row["status"] in ("FAIL", "NOT_RUN"):
                if row["build_group"] != group or not row["reason"]:
                    raise ValueError(f"{name}: missing failure details")
                cases[name] = {"status": row["status"], "reason": row["reason"], "source": str(path)}
                continue
            case = verify_case(name, row, minimum, baseline_engine)
            key = "builds" if group == "runtime" else f"{group}_builds"
            fingerprint = {
                engine: {field: report[key][engine][field] for field in ("compiler_sha256", "binary_sha256")}
                for engine in ("aila", baseline_engine)
            }
            if fingerprint != artifacts.setdefault(group, fingerprint):
                raise ValueError(f"{path}: compiler or binary changed within the {group} runs")
            cases[name] = {**case, "source": str(path), "minimum_elapsed_ns": minimum}
    return cases


def combine(first, second, baseline_engine):
    states = {row["status"] if row else "NOT_RUN" for row in (first, second)}
    reason = None
    if states & {"FAIL", "NOT_RUN", "INVALID"}:
        status = next(state for state in ("FAIL", "NOT_RUN", "INVALID") if state in states)
    elif baseline_engine == "reference" and states <= {"WITHIN", "OVER"}:
        if first["input"]["seed"] == second["input"]["seed"]:
            raise ValueError("the two Aila series must use different seeds")
        status = "OVER" if "OVER" in states else "WITHIN"
    elif first["status"] != second["status"]:
        status = "INCONCLUSIVE"
        reason = "the two series disagree on the parity threshold"
    else:
        status = first["status"]
    average = None
    if states <= {"WITHIN", "OVER"}:
        average = mean((first["ratio"], second["ratio"]))
    return {"status": status, "reason": reason, "average_ratio": average, "first": first, "second": second}


def compare_baseline(path, host, cases, configuration, artifacts):
    reference = json.loads(path.read_text())
    if reference["host"] != host:
        raise ValueError("the baseline must use the same host and pinned CPU")
    engine = configuration["baseline_engine"]
    if reference.get("baseline_engine", "rust") != engine:
        raise ValueError("the baseline must use the same comparison mode")
    if engine == "reference":
        for group, records in artifacts.items():
            earlier = reference["artifacts"].get(group)
            if earlier and earlier[engine] != records[engine]:
                raise ValueError(f"the baseline used a different reference in {group}")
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
        host, artifacts, configuration = {}, {}, {}
        first = read_series(args.first, host, artifacts, configuration)
        second = read_series(args.second, host, artifacts, configuration)
        baseline_engine = configuration["baseline_engine"]
        for engine in ("aila", baseline_engine):
            if len({group[engine]["compiler_sha256"] for group in artifacts.values()}) > 1:
                raise ValueError(f"{engine}: compiler changed between benchmark groups")
        cases = {name: combine(first.get(name), second.get(name), baseline_engine) for name in CASES}
        counts = Counter(row["status"] for row in cases.values())
        ratios = [row["average_ratio"] for row in cases.values() if row["average_ratio"] is not None]
        report = {
            "maximum_paired_ratio": MAXIMUM_PAIRED_RATIO,
            **configuration,
            "host": host,
            "artifacts": artifacts,
            "counts": dict(counts),
            "mean_ratio": mean(ratios) if ratios else None,
            "median_ratio": median(ratios) if ratios else None,
            "cases": cases,
        }
        if args.baseline:
            report["baseline"] = compare_baseline(args.baseline, host, cases, configuration, artifacts)
        with args.output.open("x") as output:
            json.dump(report, output, indent=2)
            output.write("\n")
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
        parser.error(str(error))
    states = ("WITHIN", "OVER", "INCONCLUSIVE", "NOT_RUN")
    if baseline_engine == "reference":
        states = ("WITHIN", "OVER", "INVALID", "FAIL", "NOT_RUN")
    print(", ".join(f"{state} {counts[state]}" for state in states))
    return int(counts["WITHIN"] != len(CASES))


if __name__ == "__main__":
    raise SystemExit(main())
