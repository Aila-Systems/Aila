"""Measure four existing Aila workloads against Free Pascal on Linux x86-64."""

import argparse
import json
import os
from pathlib import Path
import platform
from statistics import median
from tempfile import mkdtemp

from measure import CASES, HERE, ROOT, command_output, executable, run_case, sha256


WORK = {
    "loop-reduction": 200_000_000,
    "i64-div-rem": 80_000_000,
    "memory-read-sequential-large": 600_000,
    "memory-read-random-large": 300_000,
}
SEED = 23_591
DIGEST_FIELDS = ("digest", "warmup_digest", "input_digest")


def expected(case, iterations):
    if case.kernel.startswith("memory-"):
        state = SEED
        values, offsets = [], []
        input_digest = 0
        for index in range(case.size):
            state = (state * 1664525 + 1013904223) % 2**32
            value = state * 65536 + index
            state = (state * 1664525 + 1013904223) % 2**32
            offset = (state // 65536) % case.size
            values.append(value)
            offsets.append(offset)
            input_digest = (input_digest * 257 + value + offset) % 2147483647
        total = sum(values if case.kernel == "memory-read-sequential" else (values[i] for i in offsets))

        def digest(work):
            return (SEED + work * total + 2**63) % 2**64 - 2**63
    else:
        # An entire period of the 16-bit generator, with prefix sums for partial periods.
        states, prefix = [SEED], [0]
        for _ in range(2**16):
            state = (states[-1] * 17 + 11) % 2**16
            value = state
            if case.kernel == "i64-div-rem":
                value = state // case.size - state % case.size
            states.append(state)
            prefix.append(prefix[-1] + value)

        def digest(work):
            periods, remainder = divmod(work, 2**16)
            return periods * prefix[-1] + prefix[remainder] + states[remainder]

        input_digest = 0
    return digest(iterations), digest(iterations // 20 + 1), input_digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ailac", default=os.environ.get("AILAC", str(ROOT / "target/native/ailac")))
    parser.add_argument("--fpc", default="fpc")
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument("--repeats", type=int, default=6)
    args = parser.parse_args()
    if args.cpu not in os.sched_getaffinity(0) or args.repeats < 2 or args.repeats % 2:
        parser.error("choose an available CPU and an even repeat count of at least two")
    os.sched_setaffinity(0, {args.cpu})

    directory = ROOT / "target/runtime-perf"
    directory.mkdir(parents=True, exist_ok=True)
    output = Path(mkdtemp(prefix="pascal-", dir=directory))
    ailac, fpc = executable(args.ailac), executable(args.fpc)
    commands = {
        "aila": [ailac, "--release", HERE / "main.aila", "-o", output / "aila"],
        "pascal": [fpc, "-O3", f"-FE{output}", f"-FU{output}", f"-o{output / 'pascal'}",
                   HERE / "reference-pascal.pas"],
    }
    report = {
        "platform": platform.platform(),
        "cpu": args.cpu,
        "cpu_model": next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                          if line.startswith("model name")),
        "revision": command_output(["git", "rev-parse", "HEAD"]).stdout.strip(),
        "seed": SEED,
        "fpc_version": command_output([fpc, "-iV"]).stdout.strip(),
        "builds": {},
        "cases": {},
    }
    for engine, command in commands.items():
        built = command_output(command)
        report["builds"][engine] = {
            "command": list(map(str, command)),
            "compiler_sha256": sha256(command[0]),
            "binary_sha256": sha256(output / engine),
            "stdout": built.stdout,
            "stderr": built.stderr,
        }

    print(f"Report {output / 'report.json'}", flush=True)
    for name, iterations in WORK.items():
        case = CASES[name]
        oracle = expected(case, iterations)
        samples, ratios = [], []
        operations = iterations * case.operations_per_iteration
        for repeat in range(args.repeats):
            order = ("pascal", "aila") if repeat % 2 else ("aila", "pascal")
            pair = {engine: run_case(output, engine, case, iterations, SEED) for engine in order}
            for engine, sample in pair.items():
                if tuple(sample[key] for key in DIGEST_FIELDS) != oracle:
                    raise RuntimeError(f"{name}: {engine} differs from the independent digest {oracle}")
                if sample["elapsed_ns"] < 100_000_000:
                    raise RuntimeError(f"{name}: {engine} ran for less than 100 ms")
            samples.append(pair)
            ratios.append(pair["aila"]["elapsed_ns"] / pair["pascal"]["elapsed_ns"])
        report["cases"][name] = {
            "iterations": iterations,
            "size": case.size,
            "median_ns_per_operation": {
                engine: median(pair[engine]["elapsed_ns"] for pair in samples) / operations
                for engine in commands
            },
            "median_paired_ratio": median(ratios),
            "samples": samples,
        }
        (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
        print(f"{name:30} {median(ratios):.3f}×", flush=True)


if __name__ == "__main__":
    main()
