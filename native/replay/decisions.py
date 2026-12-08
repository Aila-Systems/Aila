"""Read and compare versioned decision observations."""

from dataclasses import dataclass
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from compare import Arguments
from events import named_record, typed
from model import ReplayError, require
from session import Compiler


DECISION = "maybe.offer.decision"
READ = "maybe.offer.decision.read"
WAITING = "maybe.offer.decision.waiting"
VALUES = ("event", "offer", "person", "forecast", "actual", "error", "closed")
IDENTIFIERS = {"event", "offer", "person"}
PARTICIPANTS = {1: "Саша", 2: "Лина"}


@dataclass(frozen=True)
class Decision:
    frame: int
    boundary: int
    fields: dict
    reads: tuple
    waiting: tuple

    def report(self, channel="explanations"):
        fields = {key: str(value) if key in IDENTIFIERS else value for key, value in self.fields.items()}
        if channel == "values":
            return {key: fields[key] for key in VALUES}
        fields.pop("readCount")
        fields.pop("waitingCount")
        fields["participantName"] = PARTICIPANTS.get(self.fields["person"])
        return {**fields, "reads": list(self.reads), "waiting": list(self.waiting)}


def observations(result, model):
    rows = []
    summary = None
    reads = []
    waiting = []

    def store():
        if summary is None:
            return
        frame, boundary, fields = summary
        require(len(reads) == fields["readCount"] and len(waiting) == fields["waitingCount"],
                f"incomplete explanation for offer {fields['offer']} at event {fields['event']}")
        rows.append(Decision(frame, boundary, fields, tuple(reads), tuple(waiting)))

    for line in result.stderr.decode(errors="replace").splitlines():
        if not line.startswith("AILOBS\t"):
            continue
        _, frame, boundary, _, schema, revision, content = line.split("\t", 6)
        if schema not in (DECISION, READ, WAITING):
            continue
        require(revision == "1", f"unsupported explanation revision {schema} {revision}")
        fields = typed(model, model.schema_type(schema, 1), named_record(content))
        if schema == DECISION:
            store()
            summary = int(frame), int(boundary), fields
            reads.clear()
            waiting.clear()
        else:
            require(summary is not None, "explanation detail has no decision")
            _, _, parent = summary
            require((fields["event"], fields["offer"]) == (parent["event"], parent["offer"]),
                    "explanation detail has a different event or offer")
            if schema == READ:
                store_name = fields["store"]
                key = fields["offer"] if store_name in ("Offers", "Replies") else fields["person"]
                reads.append({"store": store_name, "key": str(key), "present": fields["present"]})
            else:
                waiting.append({"fact": "reply", "offer": str(fields["offer"]), "author": str(fields["author"]),
                                "authorName": PARTICIPANTS.get(fields["author"])})
    store()
    return rows


def replay(compiler, source, trace, output):
    program = compiler.inspect(source)
    compiler.call("--transition-report", "--replay-data", program.source, "-o", output, release=True)
    capture = compiler.execute(output, trace)
    require(capture.returncode == 0,
            f"decision replay returned {capture.returncode}: {capture.stderr.decode(errors='replace')[-1000:]}")
    return observations(capture, program.model)


def replay_comparison(compiler, args, folder, report):
    trace = args.trace.resolve(strict=True)
    suffix = ".exe" if compiler.target == "x86_64-pc-windows-msvc" else ""
    left = replay(compiler, args.baseline, trace, folder / ("baseline" + suffix))
    right = replay(compiler, args.candidate, trace, folder / ("candidate" + suffix))
    if not left or not right:
        report.update(outcome="unavailable", missing=[side for side, rows in (("baseline", left), ("candidate", right)) if not rows])
        return 2

    def by_frame(decisions):
        frames = {}
        for decision in decisions:
            frames.setdefault(decision.frame, []).append(decision)
        return frames

    before, after = by_frame(left), by_frame(right)
    for frame in sorted(before.keys() | after.keys()):
        previous, current = before.get(frame, []), after.get(frame, [])
        baseline = [row.report(args.channel) for row in previous]
        candidate = [row.report(args.channel) for row in current]
        if baseline != candidate:
            witness = (previous or current)[0]
            report.update(outcome="different", firstDifference={
                "event": frame, "input": None, "prefixBytes": witness.boundary,
                "baseline": {"decisions": baseline}, "candidate": {"decisions": candidate},
            })
            return 1
    report["outcome"] = "same"
    return 0


def recorded_schema(path):
    with path.open("rb") as stream:
        header = stream.read(10)
        if len(header) != 10 or header[:6] != b"AILTR\x01":
            return None
        name_size = int.from_bytes(header[6:], "little")
        require(0 < name_size <= 4096, "invalid AILTR schema name length")
        return stream.read(name_size).decode()


def load_explanations(compiler, args, folder, report):
    trace = args.trace.resolve(strict=True)
    source = args.source
    if source is None:
        if recorded_schema(trace) != DECISION:
            report.update(outcome="unavailable", decisions=[])
            return 2
        source = Path(__file__).resolve().parents[2] / "examples/maybe/read-decision-trace.aila"
    suffix = ".exe" if compiler.target == "x86_64-pc-windows-msvc" else ""
    rows = replay(compiler, source, trace, folder / ("explanations" + suffix))
    report["decisions"] = [row.report() for row in rows
                           if (args.offer is None or row.fields["offer"] == args.offer)
                           and (args.event is None or row.fields["event"] == args.event)]
    report["outcome"] = "available" if rows else "unavailable"
    return 0 if rows else 2


def human_explanation(item):
    participant = item["participantName"] or item["person"]
    print(f"Event {item['event']} · offer {item['offer']} · participant {participant}")
    print(f"  Forecast {item['forecast']} · reason {item['reason']} · reply {item['actual']}")
    if item["error"] != "None":
        print(f"  Evaluation error {item['error']}")
    for dependency in item["reads"]:
        status = "present" if dependency["present"] else "missing"
        print(f"  Read {dependency['store']}[{dependency['key']}] · {status}")
    for expected in item["waiting"]:
        author = expected["authorName"] or expected["author"]
        print(f"  Waiting for the reply of {author} to offer {expected['offer']}")


def main(compiler_path, command, argv):
    parser = Arguments(prog=f"aila {command}", allow_abbrev=False)
    report = {"schemaVersion": 1, "outcome": "error"}
    if command == "compare":
        parser.add_argument("baseline", type=Path)
        parser.add_argument("candidate", type=Path)
        parser.add_argument("--channel", choices=("values", "explanations"), required=True)
        report.update(firstDifference=None, properties=[])
    else:
        parser.add_argument("--source", type=Path)
        parser.add_argument("--offer", type=int)
        parser.add_argument("--event", type=int)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--target")
    parser.add_argument("--runner", type=Path)
    parser.add_argument("--release", action="store_true")
    try:
        args = parser.parse_intermixed_args(argv)
        compiler = Compiler(compiler_path, args.target, args.runner, args.release)
        compiler.verify_runner()
        with TemporaryDirectory(prefix="aila-decisions-") as directory:
            folder = Path(directory)
            if command == "compare":
                report["channel"] = args.channel
                status = replay_comparison(compiler, args, folder, report)
            else:
                status = load_explanations(compiler, args, folder, report)
    except (OSError, ValueError, UnicodeError, ReplayError) as error:
        report["error"] = {"message": str(error)}
        status = 2
    if "--json" in argv:
        print(json.dumps(report, ensure_ascii=False))
    elif report["outcome"] == "error":
        print(report["error"]["message"], file=sys.stderr)
    elif report["outcome"] == "unavailable":
        print("No recorded decision explanations.", file=sys.stderr)
    elif command == "compare":
        print(f"Decision {report['channel']} {report['outcome']}.")
        if report["firstDifference"]:
            print(json.dumps(report["firstDifference"], ensure_ascii=False))
    else:
        for item in report["decisions"]:
            human_explanation(item)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3:]))
