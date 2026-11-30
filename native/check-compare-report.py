"""Exercise the versioned comparison report through checkout or installed CLI."""
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent.parent
CLI = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "native" / "aila"
PACKET = ROOT / "examples" / "packet"


def run(*args, status=0, **kwargs):
    result = subprocess.run([CLI, *args], cwd=ROOT, capture_output=True, timeout=45, **kwargs)
    assert result.returncode == status, result
    return result


def compare(left, right, replay, status):
    result = run("compare", "--json", left, right, replay, status=status)
    report = json.loads(result.stdout)
    assert report["schemaVersion"] == 1, report
    return report


with TemporaryDirectory(prefix="aila compare трасса ") as work:
    work = Path(work)
    baseline = PACKET / "position.aila"
    candidate = PACKET / "position-regression.aila"
    trace = PACKET / "late-packet.trace"

    gps = compare(baseline, candidate, trace, 1)
    difference = gps["firstDifference"]
    assert gps["outcome"] == "different"
    assert difference["event"] == 2
    assert difference["input"] == {"measuredAt": "11:55", "receivedAt": "12:02", "position": "P2"}
    assert difference["baseline"]["result"]["position"] == "P1"
    assert difference["baseline"]["action"] == "ignored"
    assert "measured_at" in difference["baseline"]["condition"]
    assert difference["candidate"]["result"]["position"] == "P2"
    assert difference["candidate"]["action"] == "updated"
    assert "received_at" in difference["candidate"]["condition"]
    assert [(item["version"], item["name"], item["status"], item["event"]) for item in gps["properties"]] == [
        ("baseline", "position_stays_fresh", "passed", None),
        ("candidate", "position_stays_fresh", "violated", 2),
    ]

    same = compare(baseline, baseline, trace, 0)
    assert same["outcome"] == "same" and same["firstDifference"] is None
    no_violation = work / "различие без нарушения.trace"
    no_violation.write_text("12:00 12:01 P1\n12:00 12:02 Точка_2\n", encoding="utf-8")
    different = compare(baseline, candidate, no_violation, 0)
    assert different["outcome"] == "different"
    assert different["firstDifference"]["input"]["position"] == "Точка_2"
    assert all(item["status"] == "passed" for item in different["properties"])
    invalid = work / "invalid.trace"
    invalid.write_text("invalid\n")
    error = compare(baseline, candidate, invalid, 2)
    assert error["outcome"] == "error" and "expected two times" in error["error"]["message"]

    human = run("compare", baseline, candidate, trace, status=1)
    assert b"First behavioral difference at event 2:" in human.stdout

    main = ROOT / "examples" / "state-transport" / "src" / "main.aila"
    transport = main.with_name("transport.aila")
    altered = work / "main.aila"
    altered.write_bytes(main.read_bytes())
    altered.with_name("transport.aila").write_text(transport.read_text().replace(
        "fix.measured_at > position.measured_at", "fix.measured_at >= position.measured_at"
    ))
    emitter = work / "emit"
    run("compile", main, emitter)
    binary_trace = work / "transport.ailtr"
    binary_trace.write_bytes(subprocess.check_output([emitter, "--emit"], timeout=10))
    typed = compare(main, altered, binary_trace, 1)
    assert typed["traceFormat"] == "ailtr" and typed["outcome"] == "different", typed
    event = typed["firstDifference"]
    assert event["event"] == 2 and event["prefixBytes"] > 0
    assert event["baseline"]["records"] and event["candidate"]["records"]
    assert typed["properties"] and all(item["declaredBy"] == "baseline" for item in typed["properties"])

print(f"Packet and AILTR compare reports passed via {CLI}")
