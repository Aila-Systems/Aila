"""Generate typed GPS traces with the example's own AILTR writer."""

from pathlib import Path
import json
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

from counterexample import Probe, arguments, replay_command, save_trace
from model import ReplayError, require
from session import Compiler


GENERATOR = {"name": "state-transport", "version": 1}
MASK = (1 << 64) - 1


class Packets:
    def __init__(self, seed, vehicles):
        self.state = seed
        self.vehicles = vehicles

    def choose(self, count):
        # The LCG and its high-word selection are part of the generator version.
        self.state = (6364136223846793005 * self.state + 1442695040888963407) & MASK
        return (self.state >> 32) % count

    def sequence(self, count):
        previous = {}
        packets = bytearray()
        for _ in range(count):
            vehicle = self.vehicles[self.choose(len(self.vehicles))]
            kind = self.choose(4)
            last = previous.get(vehicle)
            time, x = (0, 0) if last is None else last
            if last is None or kind == 0:
                time += 1 + self.choose(4)
                x = self.choose(201) - 100
                previous[vehicle] = time, x
            elif kind == 1:
                x = (x + 101 + self.choose(200)) % 201 - 100
                previous[vehicle] = time, x
            elif kind == 2:
                time = max(0, time - 1 - self.choose(4))
                x = self.choose(201) - 100
            packets.extend(struct.pack("<Bqq", vehicle, time, x))
        return packets


def search(args, compiler, report, directory):
    probe = Probe(compiler, args)
    generator = directory / "gps-writer"
    source = Path(__file__).resolve().parents[2] / "examples/state-transport/src/search_input.aila"
    Compiler(compiler.path).call(source, "-o", generator)
    packets = Packets(args.seed, args.vehicles)
    report.update(generator={**GENERATOR, "seed": args.seed, "events": args.events, "vehicles": args.vehicles},
                  invalidTrials=0, runs=0)
    with probe.pair:
        probe.trace = directory / "attempt.ailtr"
        for attempt in range(1, args.budget + 1):
            encoded = subprocess.run([generator], input=packets.sequence(args.events), capture_output=True, check=False)
            require(encoded.returncode == 0, f"GPS writer failed: {encoded.stderr.decode(errors='replace')}")
            report["runs"] = attempt
            try:
                sample = probe.check(encoded.stdout)
            except ReplayError as error:
                report["invalidTrials"] += 1
                report["lastInvalidTrace"] = str(error)
                continue
            if sample.witness is None:
                continue
            save_trace(args.output, encoded.stdout)
            report.update(outcome="found", failure=sample.witness.report(), stopReason="found", frames=len(sample.ends),
                          output=str(args.output), replay=replay_command(args, args.output))
            return 0
    require(report["invalidTrials"] < report["runs"], "none of the generated traces could be checked")
    report.update(outcome="no-counterexample", stopReason="budget")
    return 1


def main(compiler_path, launcher, argv):
    report = {"schemaVersion": 1, "outcome": "error"}
    try:
        args = arguments(argv, search=True)
        args.launcher = launcher
        args.compiler = str(Path(compiler_path).resolve())
        with TemporaryDirectory(prefix="aila-search-") as directory:
            status = search(args, Compiler(compiler_path, args.target, args.runner, args.release), report, Path(directory))
    except (OSError, ValueError, UnicodeError, ReplayError) as error:
        report["error"] = {"message": str(error)}
        status = 2
    if "--json" in argv:
        print(json.dumps(report, ensure_ascii=False))
    elif status == 0:
        print(f"Found a counterexample after {report['runs']} replays. Trace {report['output']}.")
        print(f"To replay from {report['replay']['cwd']}: {report['replay']['shell']}")
    else:
        print(report.get("error", {}).get("message", f"No counterexample in {report.get('runs', 0)} replays."),
              file=sys.stderr)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3:]))
