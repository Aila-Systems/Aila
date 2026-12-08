"""Entry point for aila compare with an explicit edit-intent contract."""

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from evaluate import check_capture, declaration_changes, rights
from intent import read_intent
from model import ReplayError, require
from session import Compiler, ReplayPair


class Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise ReplayError(message)


def arguments(values):
    parser = Arguments(prog="aila compare", allow_abbrev=False)
    parser.add_argument("sources", nargs="*", type=Path, metavar="SOURCE")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--intent", type=Path, metavar="FILE")
    mode.add_argument("--intent-baseline", type=Path, metavar="SOURCE")
    parser.add_argument("--json", action="store_true", dest="json_output")
    parser.add_argument("--require-intent-match", action="store_true")
    parser.add_argument("--prefix", type=Path, metavar="FILE")
    parser.add_argument("--runner", type=Path, metavar="PATH")
    parser.add_argument("--target")
    parser.add_argument("--release", action="store_true")
    args = parser.parse_intermixed_args(values)
    if args.intent_baseline:
        require(not args.sources and not args.prefix and not args.require_intent_match and not args.runner and not args.release,
                "--intent-baseline accepts one source and optional --target and --json")
    else:
        require(len(args.sources) == 3, "--intent requires BASELINE CANDIDATE TRACE")
    return args


def compare(args, compiler, report):
    if args.intent_baseline:
        report["baselineRevision"] = compiler.revision(args.intent_baseline.resolve(strict=True))
        report["outcome"] = "revision"
        return 0
    source, changed, trace_path = args.sources
    baseline = compiler.inspect(source)
    candidate = compiler.inspect(changed)
    report["baselineRevision"] = baseline.digest
    report["candidateRevision"] = candidate.digest
    intent = read_intent(args.intent, baseline.model, candidate.model, baseline.digest)
    report["rights"] = rights(baseline.model, candidate.model, intent)
    report["propertyDeclarationsRemoved"] = declaration_changes(baseline.model, candidate.model, intent)

    trace_data = trace_path.read_bytes()
    require(not trace_data or trace_data.startswith(b"AILTR\x01"), "intent comparison requires an AILTR trace")
    with TemporaryDirectory(prefix="aila-replay-trace-") as directory, ReplayPair(compiler, baseline, candidate) as pair:
        trace = Path(directory) / "trace.ailtr"
        trace.write_bytes(trace_data)
        capture = pair.replay(trace)
    check_capture(report, capture, baseline.model, candidate.model, intent, len(trace_data))
    violation = (any(not item["covered"] for item in report["rights"]["added"]) or
                 any(not item["covered"] for item in report["propertyDeclarationsRemoved"]) or
                 any(item["status"] == "violated" and not item["covered"] for item in report["properties"]) or
                 report["firstDifference"] is not None or report["stdoutChanged"] or report["stderrChanged"])
    if args.require_intent_match and not report["matchedEvents"]:
        report["requiredMatchMissing"] = True
        violation = True
    if args.prefix and violation:
        positions = [item["prefixBytes"] for item in report["properties"]
                     if item["status"] == "violated" and not item["covered"]]
        if report["firstDifference"]:
            positions.append(report["firstDifference"]["prefixBytes"])
        if positions:
            with args.prefix.open("xb") as output:
                output.write(trace_data[:min(positions)])
            report["prefix"] = str(args.prefix)
    report["outcome"] = "violated" if violation else "satisfied"
    return int(violation)


def human(report):
    if report["outcome"] == "revision":
        print(report["baselineRevision"])
        return
    print(f"Intent {report['outcome']}. Matched events {report['matchedEvents']}.")
    for item in report["rights"]["added"]:
        status = "permitted" if item["covered"] else "forbidden"
        print(f"  {status} {item['operation']} {item['state']}[{item['key']}] in {item['transition']}")
    for item in report["propertyDeclarationsRemoved"]:
        status = "permitted removal" if item["covered"] else "forbidden removal"
        print(f"  {status} of {item['transition']}.{item['name']}")
    if report["firstDifference"] is not None:
        item = report["firstDifference"]
        print(f"  First forbidden difference at event {item['event']}")
        print(json.dumps(item, ensure_ascii=False))
    for prop in report["properties"]:
        if prop["status"] != "passed":
            covered = " and covered by intent" if prop["covered"] else ""
            print(f"  Original {prop['transition']}.{prop['name']} {prop['status']}{covered} at event {prop['event']}")
    if report["stdoutChanged"]:
        print("  Standard output changed.")
    if report["stderrChanged"]:
        print("  Standard error changed.")
    if report.get("requiredMatchMissing"):
        print("  No events matched an allowance.")
    if "error" in report:
        print(report["error"]["message"], file=sys.stderr)


def main(compiler_path, argv):
    report = {"schemaVersion": 1, "traceFormat": "ailtr", "outcome": "error",
              "rights": {"added": [], "removed": []}, "propertyDeclarationsRemoved": [],
              "allowedDifferences": [], "firstDifference": None, "properties": [], "matchedEvents": 0}
    try:
        args = arguments(argv)
        status = compare(args, Compiler(compiler_path, args.target, args.runner, args.release), report)
    except (OSError, ValueError, UnicodeError, ReplayError) as error:
        report["error"] = {"message": str(error)}
        status = 2
    if "--json" in argv[:argv.index("--") if "--" in argv else len(argv)]:
        print(json.dumps(report, ensure_ascii=False))
    else:
        human(report)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
