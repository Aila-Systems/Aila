"""Find and retain a reproducible failure on a typed AILTR trace."""

from dataclasses import dataclass
import json
from pathlib import Path
import shlex
import sys
from tempfile import TemporaryDirectory

from compare import Arguments
from evaluate import check_capture
from intent import Intent, read_intent
from model import ReplayError, require
from session import Compiler, ReplayPair


@dataclass(frozen=True)
class Witness:
    identity: dict
    event: int
    end: int

    def report(self):
        return {**self.identity, "event": self.event, "prefixBytes": self.end}


@dataclass(frozen=True)
class Sample:
    ends: tuple
    witness: Witness | None

    def frames(self, content):
        return tuple(content[start:end] for start, end in zip((0, *self.ends), self.ends))


class Probe:
    def __init__(self, compiler, args):
        baseline = compiler.inspect(args.baseline)
        candidate = compiler.inspect(args.candidate)
        self.baseline = baseline.model
        self.candidate = candidate.model
        self.intent = Intent((), frozenset())
        self.uses_intent = args.intent is not None
        if self.uses_intent:
            self.intent = read_intent(args.intent, self.baseline, self.candidate, baseline.digest)
        self.property = None
        if args.property:
            options = {(transition, name) for transition, name in self.baseline.properties
                       if args.property in (name, f"{transition}.{name}")}
            require(len(options) == 1, f"unknown or ambiguous original property: {args.property}")
            self.property = options.pop()
        self.side = args.side
        require(self.side == "candidate" or self.property is not None, "--side baseline requires --property")
        self.pair = ReplayPair(compiler, baseline, candidate, capture_baseline=self.side == "baseline")
        self.trace = None
        self.runs = 0

    def check(self, data):
        require(not data or data.startswith(b"AILTR\x01"), "counterexamples require an AILTR trace")
        self.trace.write_bytes(data)
        self.runs += 1
        capture = self.pair.replay(self.trace)
        report = {"properties": [], "firstDifference": None, "allowedDifferences": []}
        ends = check_capture(report, capture, self.baseline, self.candidate, self.intent, len(data))
        witness = self.first(report)
        return Sample(ends, witness)

    def first(self, report):
        item = report["firstDifference"]
        if self.property or self.uses_intent:
            for result in report["properties"]:
                identity = (result["transition"], result["name"])
                if (self.property is not None and identity != self.property) or result["version"] != self.side:
                    continue
                if result["status"] == "violated" and not result["covered"]:
                    if self.property or item is None or result["event"] < item["event"]:
                        signature = {"kind": "property", "transition": result["transition"], "name": result["name"],
                                     "side": result["version"], "subjects": result["subjects"]}
                        if self.uses_intent:
                            signature["intentViolation"] = True
                        return Witness(signature, result["event"], result["prefixBytes"])
                    break
        if self.property:
            return None
        if item is None:
            return None
        fields = ("kind", "transition", "state", "key", "field", "schema", "inputSchema")
        signature = {name: item[name] for name in fields if name in item}
        if "key" not in signature:
            signature["subjects"] = item["subjects"]
        if item["kind"] == "transition":
            signature.update(baselineTransition=item["baseline"], candidateTransition=item["candidate"])
        if self.uses_intent:
            signature["intentViolation"] = True
        return Witness(signature, item["event"], item["prefixBytes"])


def without_block(frames, start, width):
    return frames[:start] + frames[start + width:]


class Reducer:
    def __init__(self, probe, budget):
        self.probe = probe
        self.budget = budget
        self.frames = ()
        self.witness = None
        self.rejected = 0

    def try_frames(self, frames):
        if self.probe.runs >= self.budget:
            return False
        try:
            sample = self.probe.check(b"".join(frames))
        except ReplayError:
            self.rejected += 1
            return False
        if sample.witness is None or sample.witness.identity != self.witness.identity:
            return False
        self.frames = frames
        self.witness = sample.witness
        return True

    def minimize(self, frames, witness):
        self.frames, self.witness = frames, witness
        if witness.event < len(frames):
            self.try_frames(frames[:witness.event])
        width = len(self.frames) // 2
        while width >= 2 and self.probe.runs < self.budget:
            for start in range(0, len(self.frames), width):
                if self.probe.runs >= self.budget:
                    break
                if self.try_frames(without_block(self.frames, start, width)):
                    break
            else:
                width //= 2
        # A complete unsuccessful pass over the final trace proves the
        # one-frame claim. Any successful deletion invalidates that pass.
        index = 0
        while index < len(self.frames):
            if self.probe.runs >= self.budget:
                return False
            if self.try_frames(without_block(self.frames, index, 1)):
                index = 0
            else:
                index += 1
        return True


def replay_command(args, output):
    reference = args.baseline if args.side == "baseline" else args.candidate
    command = ["env", f"AILAC={args.compiler}", args.launcher, "compare", "--json",
               str(args.baseline.resolve()), str(reference.resolve()), str(output.resolve())]
    if args.intent:
        command += ["--intent", str(args.intent.resolve())]
    if args.target:
        command += ["--target", args.target]
    if args.runner:
        command += ["--runner", str(args.runner.resolve())]
    if args.release:
        command.append("--release")
    return {"argv": command, "cwd": str(Path.cwd()), "shell": shlex.join(command)}


def save_trace(output, content):
    artifact = output.open("xb")
    try:
        with artifact:
            artifact.write(content)
    except OSError:
        output.unlink(missing_ok=True)
        raise


def reduce_trace(args, compiler, report):
    content = args.trace.read_bytes()
    probe = Probe(compiler, args)
    report["runs"] = 0
    with TemporaryDirectory(prefix="aila-reduce-") as directory, probe.pair:
        probe.trace = Path(directory) / "attempt.ailtr"
        try:
            sample = probe.check(content)
            report["originalFrames"] = len(sample.ends)
            if sample.witness is None:
                report.update(outcome="no-counterexample", stopReason="no-counterexample")
                return 1
            reducer = Reducer(probe, args.budget)
            minimal = reducer.minimize(sample.frames(content), sample.witness)
            save_trace(args.output, b"".join(reducer.frames))
            report.update(outcome="reduced", failure=reducer.witness.report(),
                          stopReason="one-frame-minimal" if minimal else "budget",
                          singleFrameMinimal=minimal, finalFrames=len(reducer.frames), invalidTrials=reducer.rejected,
                          output=str(args.output), replay=replay_command(args, args.output))
            return 0
        finally:
            report["runs"] = probe.runs


def arguments(argv, search=False):
    parser = Arguments(prog="aila search" if search else "aila reduce", allow_abbrev=False)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    if search:
        parser.add_argument("--seed", type=int, required=True)
        parser.add_argument("--events", type=int, default=16)
        parser.add_argument("--vehicles", type=int, nargs=2, default=(7, 8), metavar=("FIRST", "SECOND"))
    else:
        parser.add_argument("trace", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--property", metavar="NAME")
    parser.add_argument("--side", choices=("baseline", "candidate"), default="candidate")
    parser.add_argument("--intent", type=Path)
    parser.add_argument("--budget", type=int, default=128)
    parser.add_argument("--runner", type=Path)
    parser.add_argument("--target")
    parser.add_argument("--release", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_intermixed_args(argv)
    require(args.budget >= 1, "--budget must allow at least one replay")
    require(not args.output.exists(), f"output already exists: {args.output}")
    if search:
        require(0 <= args.seed < 1 << 64, "--seed must fit an unsigned 64-bit integer")
        require(args.events >= 1, "--events must be positive")
        require(len(set(args.vehicles)) == 2 and all(0 <= key <= 255 for key in args.vehicles),
                "--vehicles expects two distinct vehicle IDs between 0 and 255")
    return args


def main(compiler_path, launcher, argv):
    report = {"schemaVersion": 1, "outcome": "error"}
    try:
        args = arguments(argv)
        args.launcher = launcher
        args.compiler = str(Path(compiler_path).resolve())
        status = reduce_trace(args, Compiler(compiler_path, args.target, args.runner, args.release), report)
    except (OSError, ValueError, UnicodeError, ReplayError) as error:
        report["error"] = {"message": str(error)}
        status = 2
    if "--json" in argv:
        print(json.dumps(report, ensure_ascii=False))
    elif status == 0:
        print(f"Reduced {report['originalFrames']} to {report['finalFrames']} frames after {report['runs']} replays.")
        print(f"Stopped with {report['stopReason']}.")
        print(f"To replay from {report['replay']['cwd']}: {report['replay']['shell']}")
    else:
        print(report.get("error", {}).get("message", "The trace does not reproduce the selected failure."), file=sys.stderr)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3:]))
