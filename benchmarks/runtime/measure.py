"""Build and measure native Aila release workloads against Rust or another Aila compiler."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
from statistics import median, quantiles
import subprocess
import sys
from tempfile import mkdtemp
from time import perf_counter_ns
from typing import NamedTuple

import numeric


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MAX_ITERATIONS = 200_000_000
MAXIMUM_PAIRED_RATIO = 1.05
NANOSECONDS_PER_MS = 1_000_000
MINIMUM_AILA_PAIRS = 7


class Case(NamedTuple):
    kernel: str
    size: int
    initial_iterations: int
    operations_per_iteration: int = 1
    group: str = "runtime"


CASES = {
    "loop-reduction": Case("loop-reduction", 1, 100_000),
    "branch-predictable": Case("branch", 65536, 100_000),
    "branch-mixed": Case("branch", 32768, 100_000),
    "i64-div-rem": Case("i64-div-rem", 997, 100_000),
    "call-leaf": Case("call-leaf", 1, 50_000),
    "call-nested": Case("call-nested", 1, 50_000),
    "call-recursive": Case("call-recursive", 1, 25_000),
    "bytes-scan-short": Case("bytes-scan", 64, 500, 64),
    "bytes-scan-large": Case("bytes-scan", 4096, 20, 4096),
}
for operation in ("read-sequential", "read-random", "update-sequential", "update-random", "list-sum"):
    kernel = f"memory-{operation}"
    for scale, size, initial_passes in (("short", 64, 500), ("large", 4096, 20)):
        CASES[f"{kernel}-{scale}"] = Case(kernel, size, initial_passes, size)
for kernel in ("byte-find-tail", "byte-find-miss", "byte-equal", "byte-different-tail"):
    for scale, size, initial_passes in (("short", 64, 500), ("large", 4096, 20)):
        CASES[f"{kernel}-{scale}"] = Case(kernel, size, initial_passes)
for kernel in ("copy-disjoint", "copy-overlap-left", "copy-overlap-right"):
    for scale, size, initial_passes in (("short", 64, 500), ("large", 4096, 20)):
        CASES[f"{kernel}-{scale}"] = Case(kernel, size, initial_passes, group="copy")
for kernel in numeric.KERNELS:
    CASES[kernel] = Case(kernel, 1, 100_000, group="numeric")
for kernel in ("utf8-validate-valid", "utf8-validate-invalid", "utf8-walk", "utf8-find-tail", "utf8-find-miss"):
    for scale, size, initial_passes in (("short", 64, 500), ("large", 4096, 20)):
        CASES[f"{kernel}-{scale}"] = Case(kernel, size, initial_passes, group="utf8")
for kernel in ("call-method", "call-virtual-single", "call-interface-single", "call-interface-mixed",
               "call-owned-ok", "call-owned-error", "call-owned-result-ok", "call-owned-result-error"):
    CASES[kernel] = Case(kernel, 1, 50_000, group="methods")
for scale, size in (("short", 1), ("large", 4096)):
    CASES[f"buffer-reuse-{scale}"] = Case("buffer-reuse", size, 50_000, group="buffers")
for scale, size in (("short", 64), ("large", 4096)):
    CASES[f"buffer-grow-{scale}"] = Case("buffer-grow", size, 10_000, group="buffers")
    CASES[f"buffer-grow-written-{scale}"] = Case("buffer-grow-written", size, 10_000, group="buffers")
for kernel in ("list-append", "list-access", "list-walk", "map-insert", "map-lookup", "map-remove-restore"):
    for scale, size in (("short", 64), ("large", 4096)):
        operations = size * 2 if kernel == "map-lookup" else size
        initial_passes = 1 if kernel == "map-remove-restore" else 30
        CASES[f"{kernel}-{scale}"] = Case(kernel, size, initial_passes, operations, "collections")
for kernel in ("record-create", "record-pass", "list-slice"):
    for scale, size in (("short", 64), ("large", 4096)):
        CASES[f"{kernel}-{scale}"] = Case(kernel, size, 30, size, "values")

OWNED_RESULT_REFERENCES = {
    "call-owned-result-ok": "call-owned-ok",
    "call-owned-result-error": "call-owned-error",
}


def command_output(command, *, text=True, timeout=120):
    command = [os.fspath(arg) for arg in command]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=text, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{command!r} exited with {result.returncode}\n{result.stderr}")
    return result


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def executable(name):
    path = shutil.which(name)
    if path is None:
        raise ValueError(f"Executable missing: {name}")
    return Path(path).absolute()


def timed(command, output, name, *, timeout):
    command = [os.fspath(arg) for arg in command]
    rss = output / f".{name}.rss"
    start = perf_counter_ns()
    result = command_output(["/usr/bin/time", "-f", "%M", "-o", rss, "--", *command],
                            timeout=timeout)
    wall_ns = perf_counter_ns() - start
    return result, {
        "command": command,
        "process_wall_ns": wall_ns,
        "peak_rss_kib": int(rss.read_text().strip()),
    }


def build(output, ailac, compiler, group, baseline_engine="rust"):
    generation_inputs = set()
    if group == "copy":
        aila_source = HERE / "copy.aila"
        rust_inputs = [HERE / "copy.rs"]
    elif group == "numeric":
        aila_source = output / "numbers.aila"
        aila_source.write_text(numeric.aila_source())
        generation_inputs = {HERE / "numbers.aila", HERE / "numeric.py"}
        rust_inputs = [HERE / "numbers.rs"]
    elif group == "utf8":
        aila_source = HERE / "utf8.aila"
        rust_inputs = [HERE / "utf8.rs"]
    elif group == "methods":
        aila_source = HERE / "methods.aila"
        rust_inputs = [HERE / "methods.rs"]
    elif group == "buffers":
        aila_source = HERE / "buffers.aila"
        rust_inputs = [HERE / "buffers.rs"]
    elif group == "collections":
        aila_source = HERE / "collections.aila"
        rust_inputs = [HERE / "collections.rs"]
    elif group == "values":
        aila_source = HERE / "values.aila"
        rust_inputs = [HERE / "values.rs"]
    else:
        aila_source = HERE / "main.aila"
        rust_inputs = [HERE / "reference.rs", HERE / "byte_kernels.rs", HERE / "memory.rs"]
    records = {}
    for name, tool in (("aila", ailac), (baseline_engine, compiler)):
        if name == "rust":
            dependency_command = []
            inputs = rust_inputs
            command = [tool, "--edition=2021", "-C", "opt-level=3", "-C", "target-cpu=x86-64", inputs[0]]
        else:
            dependency_command = [tool, "--dependencies", aila_source]
            command = [tool, "--release", aila_source]
        image = output / name
        command.extend(["-o", image])
        try:
            if dependency_command:
                paths = command_output(dependency_command, text=False).stdout.split(b"\0")
                inputs = sorted({Path(os.fsdecode(path)) for path in paths if path}
                                | {aila_source} | generation_inputs)
            result, record = timed(command, output, f"build-{name}", timeout=120)
        except (RuntimeError, subprocess.TimeoutExpired) as error:
            if baseline_engine == "rust":
                raise
            records[name] = {
                "status": "FAIL",
                "reason": str(error),
                "command": list(map(os.fspath, command)),
                "compiler_sha256": sha256(tool),
            }
            continue
        records[name] = {
            **record,
            "diagnostics": result.stderr,
            "compiler_sha256": sha256(tool),
            "binary_sha256": sha256(image),
            "binary_bytes": image.stat().st_size,
            "inputs_sha256": {str(path): sha256(path) for path in inputs},
        }
    if baseline_engine == "rust":
        records["rust"]["toolchain"] = command_output([compiler, "--version", "--verbose"]).stdout
        rust_sysroot = Path(command_output([compiler, "--print", "sysroot"]).stdout.strip())
        rust_binary = rust_sysroot / "bin/rustc"
        if rust_binary.is_file():
            records["rust"]["toolchain_binary_sha256"] = sha256(rust_binary)
    return records


def case_arguments(engine, case, iterations, seed):
    kernel = case.kernel
    if engine == "rust":
        kernel = OWNED_RESULT_REFERENCES.get(kernel, kernel)
        if kernel == "memory-list-sum":
            kernel = "memory-read-sequential"
    return [kernel, str(iterations), str(case.size), str(seed)]


def run_case(output, engine, case, iterations, seed):
    command = [output / engine, *case_arguments(engine, case, iterations, seed)]
    result, record = timed(command, output, engine, timeout=60)
    try:
        lines = result.stdout.splitlines()
        fields = dict(line.split("=", 1) for line in lines)
        if len(lines) != 4 or set(fields) != {"elapsed_ns", "input_digest", "digest", "warmup_digest"}:
            raise ValueError(fields)
        values = {key: int(value) for key, value in fields.items()}
        if values["elapsed_ns"] < 0:
            raise ValueError(values)
    except ValueError as error:
        raise RuntimeError(f"Unexpected {engine} output for {case}: {result.stdout!r}") from error
    return {**record, **values}


def verify_pair(case, pair, expected=None, baseline_engine="rust"):
    def outputs(values):
        return values["digest"], values["warmup_digest"], values["input_digest"]

    oracle = outputs(pair[baseline_engine])
    candidate = outputs(pair["aila"])
    if candidate != oracle or (expected is not None and oracle != expected):
        raise RuntimeError(f"{case}: output mismatch, expected {expected}, {baseline_engine} {oracle}, Aila {candidate}")
    return oracle


def run_pair(output, case, iterations, seed, order):
    return {engine: run_case(output, engine, case, iterations, seed) for engine in order}


def copy_oracle(case, iterations, seed):
    size = case.size
    disjoint = case.kernel == "copy-disjoint"
    length = 2 * size + 3 if disjoint else size + 3
    initial = []
    state = seed
    for index in range(length):
        state = (state * 1664525 + 1013904223) & 0xFFFFFFFF
        initial.append((state << 16) + index)

    def digest(cells):
        result = 0
        for cell in cells:
            result = (result * 257 + cell) % 2147483647
        return result

    def after_copies(count):
        cells = initial.copy()
        if disjoint:
            cells[size + 2:2 * size + 2] = initial[1:size + 1]
        elif case.kernel == "copy-overlap-left":
            for index in range(1, size + 1):
                cells[index] = initial[min(index + count, size + 1)]
        else:
            for index in range(2, size + 2):
                cells[index] = initial[max(index - count, 1)]
        return digest(cells)

    return after_copies(iterations), after_copies(iterations // 20 + 1), digest(initial)


def utf8_oracle(case, iterations, seed):
    body_size = case.size - 7
    blocks, extra = divmod(body_size, 10)
    text = "".join(chr(65 + (seed + 10 * index) % 26) + "é€🙂" for index in range(blocks))
    text += "".join(chr(65 + (seed + 10 * blocks + index) % 26) for index in range(extra))
    data = (text + "終🚀").encode()
    if case.kernel == "utf8-validate-invalid":
        data = data[:-1] + b"\xff"

    def digest(octets):
        result = 0
        for byte in octets:
            result = (result * 257 + byte) % 2147483647
        return result

    input_digest = digest(data)
    if case.kernel.startswith("utf8-validate-"):
        try:
            data.decode()
            value = -1
        except UnicodeDecodeError as error:
            value = error.start
    elif case.kernel == "utf8-walk":
        value = sum(map(ord, data.decode()))
    else:
        pattern = ("終🚀" if case.kernel == "utf8-find-tail" else "終🎯").encode()
        value = data.find(pattern)
        input_digest = (input_digest * 257 + digest(pattern)) % 2147483647
    return seed + iterations * value, seed + (iterations // 20 + 1) * value, input_digest


def expected_pair(case, iterations, seed):
    if case.group == "copy":
        return copy_oracle(case, iterations, seed)
    if case.group == "numeric":
        return numeric.oracle(case.kernel, iterations, seed)
    if case.group == "utf8":
        return utf8_oracle(case, iterations, seed)
    if case.group == "methods":
        return methods_oracle(case.kernel, iterations, seed)
    if case.group == "collections":
        return collections_oracle(case, iterations, seed)
    if case.group == "values":
        return values_oracle(case, iterations, seed)
    if case.kernel in ("buffer-grow", "buffer-grow-written"):
        pattern = [case.size + ((seed + index * 17) & 255) for index in range(case.size)]
        if case.kernel == "buffer-grow-written":
            pattern[0] = case.size + ((seed + 1) & 255)

        def grow_digest(work):
            cycles, remainder = divmod(work, case.size)
            return seed + cycles * sum(pattern) + sum(pattern[:remainder])

        return grow_digest(iterations), grow_digest(iterations // 20 + 1), seed
    if case.group == "buffers":
        return seed + iterations, seed + (iterations // 20 + 1), seed
    return None


def collections_oracle(case, iterations, seed):
    size = case.size
    values = [(index * 73 + seed * 31) % 131072 - 65536 for index in range(size)]
    data = seed
    for index, value in enumerate(values):
        data = (data * 257 + value + 65536) % 2147483647
        for number in (index * 2, index * 2 + 1):
            high = (number * 40503 + seed * 17) // 256 % 65536
            low = (number * 97 + seed) % 65536
            data = (data * 257 + (high << 32) + low) % 2147483647

    if case.kernel in ("list-append", "map-insert"):
        contributions = [size + values[(seed + index * 17) % size] for index in range(size)]
        cycle = sum(contributions)

        def digest(work):
            rounds, extra = divmod(work, size)
            return seed + rounds * cycle + sum(contributions[:extra])
    else:
        contribution = sum(values)
        if case.kernel in ("map-lookup", "map-remove-restore"):
            contribution += size * 4

        def digest(work):
            return seed + work * contribution

    return digest(iterations), digest(iterations // 20 + 1), data


def values_oracle(case, iterations, seed):
    size = case.size
    fixture = seed * 65537 + size
    if case.kernel == "list-slice":
        values = [(index * 73 + seed * 13) % 65536 - 32768 for index in range(size)]
        for value in values:
            fixture = (fixture * 257 + value + 32768) % 2147483647
        per_pass = sum(size - index + 3 * value + 5 * values[-1] for index, value in enumerate(values))
        return seed + iterations * per_pass, seed + (iterations // 20 + 1) * per_pass, fixture

    immutable = 3 * (seed - 32768) + 5 * (seed % 257) + size
    state = seed
    prefix = [0]
    for _ in range(65536):
        state = (state * 17 + 11) % 65536
        if case.kernel == "record-create":
            result = 3 * (state - 32768) + 5 * ((state + size) % 257) + state // 8 + state % 17
        else:
            result = immutable + state
        prefix.append(prefix[-1] + result)

    def digest(work):
        rounds, extra = divmod(work * size, 65536)
        return seed + rounds * prefix[-1] + prefix[extra]

    return digest(iterations), digest(iterations // 20 + 1), fixture


def methods_oracle(kernel, iterations, seed):
    kernel = OWNED_RESULT_REFERENCES.get(kernel, kernel)
    # This generator visits each 16-bit input once and then repeats.
    period = 65536
    state = seed
    prefix = [0]
    for _ in range(period):
        state = (state * 17 + 11) % period
        value = state + 3
        if kernel == "call-owned-ok":
            value = state % 256
        elif kernel == "call-owned-error":
            value = -(state % 256) - 1
        elif kernel == "call-interface-mixed" and state >= 32768:
            value = state - 5
        prefix.append(prefix[-1] + value)

    def result(work):
        cycles, remainder = divmod(work, period)
        return seed + cycles * prefix[-1] + prefix[remainder]

    return result(iterations), result(iterations // 20 + 1), seed


def pair_order(round_number, baseline_engine):
    pair = ("aila", baseline_engine)
    return tuple(reversed(pair)) if round_number % 2 else pair


def calibrate(output, case, seed, minimum, maximum, baseline_engine):
    iterations = case.initial_iterations
    attempts = []
    for round_number in range(8):
        order = pair_order(round_number, baseline_engine)
        pair = run_pair(output, case, iterations, seed, order)
        expected = expected_pair(case, iterations, seed)
        verify_pair(case, pair, expected, baseline_engine)
        attempts.append({"iterations": iterations, "samples": pair})
        low, high = sorted(sample["elapsed_ns"] for sample in pair.values())
        if low >= minimum and high <= maximum:
            break
        estimated_low = min(max(sample["elapsed_ns"], 1 if engine == "rust" else NANOSECONDS_PER_MS)
                            for engine, sample in pair.items())
        wanted = math.ceil(iterations * minimum * 1.2 / estimated_low)
        allowed = int(iterations * maximum * 0.8 / max(high, NANOSECONDS_PER_MS))
        following = max(1, min(wanted, allowed, MAX_ITERATIONS))
        if following == iterations or (high <= maximum and following < iterations):
            break
        if round_number < 7:
            iterations = following
    return iterations, attempts


def timing_status(shortest, minimum, ratios, baseline_engine):
    if shortest < minimum:
        return "INCONCLUSIVE" if baseline_engine == "rust" else "INVALID", "sample below minimum duration"
    if baseline_engine == "reference":
        lower, _, upper = quantiles(ratios, method="inclusive")
        if upper - lower > 0.1 * median(ratios):
            return "INVALID", "interquartile spread exceeds 10% of the median ratio"
    return ("WITHIN" if median(ratios) <= MAXIMUM_PAIRED_RATIO else "OVER"), None


def measure(output, name, case, args, baseline_engine="rust"):
    minimum = args.min_ms * NANOSECONDS_PER_MS
    maximum = args.max_ms * NANOSECONDS_PER_MS
    if args.iterations is None:
        iterations, calibration = calibrate(output, case, args.seed, minimum, maximum, baseline_engine)
    else:
        iterations, calibration = args.iterations, []
    inputs = {"kernel": case.kernel, "iterations": iterations, "size": case.size, "seed": args.seed}
    input_sha256 = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    operations = iterations * case.operations_per_iteration
    expected = expected_pair(case, iterations, args.seed)
    samples = []
    for round_number in range(args.repeats):
        order = pair_order(round_number, baseline_engine)
        pair = run_pair(output, case, iterations, args.seed, order)
        expected = verify_pair(name, pair, expected, baseline_engine)
        samples.append({"order": order, "samples": pair})

    elapsed = {engine: [item["samples"][engine]["elapsed_ns"] for item in samples]
               for engine in ("aila", baseline_engine)}
    positive = all(value > 0 for values in elapsed.values() for value in values)
    ratios = [left / right for left, right in zip(elapsed["aila"], elapsed[baseline_engine])] if positive else []
    ratio = median(ratios) if ratios else None
    status, reason = timing_status(min(map(min, elapsed.values())), minimum, ratios, baseline_engine)
    return {
        "build_group": case.group,
        "input": inputs,
        "input_sha256": input_sha256,
        "operations": operations,
        "expected_digest": expected[0],
        "expected_warmup_digest": expected[1],
        "expected_input_digest": expected[2],
        "status": status,
        "reason": reason,
        "median_paired_ratio": ratio,
        "paired_ratios": ratios,
        "ns_per_operation": {
            engine: {"median": median(values) / operations, "min": min(values) / operations,
                     "max": max(values) / operations}
            for engine, values in elapsed.items()
        },
        "calibration": calibration,
        "samples": samples,
    }


def frozen_compiler(output):
    # Share the checksum and archive verification with the differential tests.
    sys.path.insert(0, str(ROOT / "ailac/tests"))
    from reference import REVISION, SEED, prepare_reference

    tree = prepare_reference(output)
    toolchain = output / "frozen"
    toolchain.mkdir()
    compiler = toolchain / "ailac"
    shutil.copy2(tree / SEED, compiler)
    (toolchain / "stdlib").symlink_to(tree / "stdlib", target_is_directory=True)
    return compiler, REVISION


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", action="append", choices=CASES)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--repeats", type=int)
    parser.add_argument("--seed", type=int, default=23591)
    parser.add_argument("--cpu", type=int)
    parser.add_argument("--min-ms", type=int, default=20)
    parser.add_argument("--max-ms", type=int, default=1500)
    parser.add_argument("--iterations", type=int)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--ailac", default=os.environ.get("AILAC", str(ROOT / "target/native/ailac")))
    parser.add_argument("--rustc", default=os.environ.get("RUSTC", "rustc"))
    reference = parser.add_mutually_exclusive_group()
    reference.add_argument("--frozen", action="store_true", help="use the verified pre-rewrite Aila compiler and SDK")
    reference.add_argument("--reference-ailac", help="path to another ailac with its own SDK")
    parser.add_argument("--ailac-revision", help="record the supplied candidate compiler's git revision")
    parser.add_argument("--reference-revision", help="record the supplied reference compiler's git revision")
    args = parser.parse_args()
    if args.list:
        print(*CASES, sep="\n")
        return
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        parser.error("runtime parity is measured on Linux x86-64")
    baseline_engine = "reference" if args.frozen or args.reference_ailac else "rust"
    minimum_pairs = MINIMUM_AILA_PAIRS if baseline_engine == "reference" else 1
    if args.repeats is None:
        args.repeats = MINIMUM_AILA_PAIRS if baseline_engine == "reference" else 5
    if args.reference_revision and not args.reference_ailac:
        parser.error("--reference-revision requires --reference-ailac")
    if (args.repeats < minimum_pairs or not 0 <= args.seed <= 65535 or not 1 <= args.min_ms < args.max_ms
            or (args.iterations is not None and not 1 <= args.iterations <= MAX_ITERATIONS)):
        parser.error("invalid sample count, seed, iteration count or timing limits")

    allowed_cpus = os.sched_getaffinity(0)
    cpu = min(allowed_cpus) if args.cpu is None else args.cpu
    if cpu not in allowed_cpus:
        parser.error(f"CPU {cpu} is outside process affinity")
    os.sched_setaffinity(0, {cpu})
    if args.output is None:
        directory = ROOT / "target/runtime-perf"
        directory.mkdir(parents=True, exist_ok=True)
        output = Path(mkdtemp(prefix="run-", dir=directory))
    else:
        output = args.output.absolute()
        output.mkdir(parents=True)
    report = output / "report.json"
    print(f"Report {report}", flush=True)
    cpu_model = next(line.partition(":")[2].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                     if line.startswith("model name"))
    selected = dict.fromkeys(args.case or CASES)
    groups = dict.fromkeys(CASES[name].group for name in selected)
    ailac = executable(args.ailac)
    if args.frozen:
        compiler, args.reference_revision = frozen_compiler(output)
    else:
        compiler = executable(args.reference_ailac or args.rustc)
    result = {
        "platform": platform.platform(),
        "cpu": cpu,
        "cpu_model": cpu_model,
        "working_directory": str(ROOT),
        "driver_working_directory": str(Path.cwd()),
        "command": [sys.executable, *sys.argv],
        "revision": command_output(["git", "rev-parse", "HEAD"]).stdout.strip(),
        "tree_status": command_output(["git", "status", "--porcelain"]).stdout.splitlines(),
        "baseline_engine": baseline_engine,
        "reference_revision": args.reference_revision,
        "ailac_revision": args.ailac_revision,
        "unit": "nanoseconds per operation",
        "maximum_paired_ratio": MAXIMUM_PAIRED_RATIO,
        "minimum_elapsed_ns": args.min_ms * NANOSECONDS_PER_MS,
        "calibration_cap_ns": args.max_ms * NANOSECONDS_PER_MS,
        "cases": {},
    }
    group_outputs = {}
    group_builds = {}
    for group in groups:
        group_output = output if group == "runtime" else output / group
        group_output.mkdir(exist_ok=True)
        group_outputs[group] = group_output
        key = "builds" if group == "runtime" else f"{group}_builds"
        result[key] = group_builds[group] = build(group_output, ailac, compiler, group, baseline_engine)
    for name in selected:
        case = CASES[name]
        failed_builds = [f"{engine}: {build['reason']}" for engine, build in group_builds[case.group].items()
                         if build.get("status") == "FAIL"]
        row = {"build_group": case.group, "status": "NOT_RUN", "reason": "\n".join(failed_builds)}
        if not failed_builds:
            try:
                row = measure(group_outputs[case.group], name, case, args, baseline_engine)
            except (RuntimeError, subprocess.TimeoutExpired) as error:
                if baseline_engine == "rust":
                    raise
                row.update(status="FAIL", reason=str(error))
        result["cases"][name] = row
        pending = report.with_suffix(".pending")
        pending.write_text(json.dumps(result, indent=2) + "\n")
        pending.replace(report)
        ratio = row.get("median_paired_ratio")
        formatted = f"{ratio:.3f}×" if ratio is not None else "unavailable"
        print(f"{name:22} {formatted:>12} {row['status']}", flush=True)
    return int(any(row["status"] in ("FAIL", "NOT_RUN") for row in result["cases"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
