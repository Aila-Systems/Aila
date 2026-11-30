"""Compare two release builds of the Packet and DataFrame applications."""

import argparse
from hashlib import sha256 as new_digest
import json
import os
from pathlib import Path
import platform
from runpy import run_path
from statistics import median

from measure import ROOT, command_output, sha256, timed


def packet_result(stdout):
    status, body = stdout.split("\n", 1)
    report = json.loads(body)
    change = report["firstDifference"]
    properties = [(row["version"], row["name"], row["status"], row["event"]) for row in report["properties"]]
    if (status != "1" or report["schemaVersion"] != 1 or report["traceFormat"] != "packet"
            or report["outcome"] != "different" or change["event"] != 2
            or change["input"]["position"] != "P2" or change["baseline"]["result"]["position"] != "P1"
            or change["baseline"]["action"] != "ignored" or change["candidate"]["result"]["position"] != "P2"
            or change["candidate"]["action"] != "updated" or properties != [
                ("baseline", "position_stays_fresh", "passed", None),
                ("candidate", "position_stays_fresh", "violated", 2),
            ]):
        raise RuntimeError("Packet replay disagrees with the late GPS packet fixture")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path, help="directory with packet and dataframe-scale release builds")
    parser.add_argument("after", type=Path, help="directory with packet and dataframe-scale release builds")
    parser.add_argument("--before-compiler", type=Path, required=True)
    parser.add_argument("--after-compiler", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--packets", type=int, default=16384)
    parser.add_argument("--rows", type=int, default=8192)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if args.cpu not in os.sched_getaffinity(0) or args.packets < 2 or args.rows < 1 or args.repeats < 2:
        parser.error("invalid CPU, fixture size, or repeat count")
    os.sched_setaffinity(0, {args.cpu})
    output = args.output.absolute()
    output.mkdir(parents=True)
    roots = {"before": args.before.absolute(), "after": args.after.absolute()}
    compilers = {"before": args.before_compiler.absolute(), "after": args.after_compiler.absolute()}
    trace = output / "late-packet.trace"
    examples = ROOT / "examples"
    packet = examples / "packet"
    rules = [packet / "position.aila", packet / "position-regression.aila"]
    with trace.open("wb") as target:
        target.write((packet / "late-packet.trace").read_bytes())
        for index in range(args.packets - 2):
            target.write(f"12:00 12:02 T{index}\n".encode("ascii"))

    dataframe = examples / "dataframe-scale"
    reference = run_path(str(dataframe / "measure.py"))
    source = output / "dataframe.csv"
    expected = new_digest()
    reference["prepare"](source, 0, args.rows, 17, expected)
    expected_jsonl = expected.hexdigest()
    record = {
        "cpu": args.cpu,
        "cpu_model": reference["cpu_model"](),
        "platform": platform.platform(),
        "revision": command_output(["git", "rev-parse", "HEAD"]).stdout.strip(),
        "compiler_sha256": {name: sha256(path) for name, path in compilers.items()},
        "workloads": {},
    }
    for workload in ("packet", "dataframe-scale"):
        results = []
        executable = "packet-replay" if workload == "packet" else workload
        paths = {name: base / workload / "release" / executable for name, base in roots.items()}
        for run in range(args.repeats):
            order = ("before", "after") if run % 2 == 0 else ("after", "before")
            pair = {}
            for name in order:
                if workload == "packet":
                    command = [paths[name], trace, *rules, "--json"]
                    process, sample = timed(command, output, f"packet-{run}-{name}", timeout=120)
                    pair[name] = {**sample, "seconds": sample["process_wall_ns"] / 1e9,
                                  "result": packet_result(process.stdout)}
                else:
                    target = output / f"dataframe-{run}-{name}.jsonl"
                    _, sample = timed([paths[name], source, target], output, f"dataframe-{run}-{name}", timeout=120)
                    actual = sha256(target)
                    if actual != expected_jsonl:
                        raise RuntimeError("DataFrame output disagrees with the independent CSV projection")
                    pair[name] = {**sample, "seconds": sample["process_wall_ns"] / 1e9, "output_sha256": actual}
            checked = "result" if workload == "packet" else "output_sha256"
            if pair["before"][checked] != pair["after"][checked] or (
                    results and pair["before"][checked] != results[0]["before"][checked]):
                raise RuntimeError(f"{workload} produced inconsistent output")
            results.append(pair)
        ratio = median(pair["after"]["seconds"] / pair["before"]["seconds"] for pair in results)
        detail = {"repeats": results, "median_paired_ratio": ratio,
                  "binary_sha256": {name: sha256(path) for name, path in paths.items()}}
        if workload == "packet":
            detail.update(packets=args.packets, trace_sha256=sha256(trace),
                          rule_sha256={path.name: sha256(path) for path in rules})
        else:
            detail.update(rows=args.rows, seed=17, input_sha256=sha256(source), expected_output_sha256=expected_jsonl)
        record["workloads"][workload] = detail
        (output / "report.json").write_text(json.dumps(record, indent=2) + "\n")
        print(f"{workload}: {ratio:.3f}× of the previous release build", flush=True)


if __name__ == "__main__":
    main()
