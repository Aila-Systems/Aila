"""Acceptance cases for intent compare on the state-transport example."""

import copy
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


root = Path(__file__).resolve().parent.parent
compiler = Path(sys.argv[1]).resolve()
profile = sys.argv[2:]
example = root / "examples/state-transport/src"
launch = Path(os.environ.get("AILA_COMPARE_TEST_CLI", root / "native/aila")).resolve()


def run(arguments, status=0, **kwargs):
    result = subprocess.run(arguments, capture_output=True, **kwargs)
    assert result.returncode == status, (arguments, result.returncode, result.stdout, result.stderr)
    return result.stdout


with tempfile.TemporaryDirectory(prefix="aila-intent-check-") as directory:
    work = Path(directory)
    source = (example / "transport.aila").read_text()
    source = source.replace("import { writeI64 } from \"std/io\";\n", "")
    source = re.sub(r"function writeNumber\(value\) \{.*?\n\}\n", "", source, flags=re.S)
    source = re.sub(r"    const initial .*?\n", "", source)
    source = re.sub(r"    let event = 1;\n", "", source)
    start = source.index("        let outcome =")
    end = source.index("\n    }", start)
    source = source[:start] + """        try { accept_fix(input); }
        catch (error) { if (error !== -2205) { throw error; } }
        const position = Latest[input.vehicle];
        trace.observe(Fix { vehicle: input.vehicle, measured_at: position.measured_at,
            point: input.point });""" + source[end:]
    source = source.replace("    if (initial.point.x !== 0) { fail(); }\n", "")
    source = source.replace("fix(8, 20, 80)", "fix(9, 20, 90)").replace("VehicleId(8)", "VehicleId(9)")
    source = source.replace("    trace.write(fix(7, 9, 60));", """    trace.write(fix(7, 9, 60));
    trace.write(fix(9, 19, 80));""")
    source = source.replace("function fix(", """property nonnegative_time on accept_fix(fix)
    require after.Latest[fix.vehicle].measured_at >= MeasuredAt(0);

function fix(""")
    # Use a separate published observation so the compiler must describe a
    # type that appears in neither a transition parameter nor a state value.
    source = source.replace("record Coordinates", """record PositionView schema "state-demo.position" version 1 {
    vehicle @1: VehicleId, measured_at @2: MeasuredAt, point @3: Point,
}
record Coordinates""").replace("trace.observe(Fix {", "trace.observe(PositionView {")

    def variant(name, text):
        folder = work / name
        folder.mkdir()
        (folder / "main.aila").write_bytes((example / "main.aila").read_bytes())
        (folder / "transport.aila").write_text(text)
        return folder / "main.aila"

    baseline = variant("baseline", source)
    removed = re.sub(r"^property equal_time_keeps_point.*?;\n", "", source, flags=re.S | re.M)
    edited = removed.replace("fix.measured_at > position.measured_at", """(fix.measured_at > position.measured_at ||
            (fix.vehicle === VehicleId(7) && fix.measured_at === position.measured_at))""")
    corrected = variant("corrected", edited)
    bad = variant("late", edited.replace("fix.measured_at > position.measured_at",
            "fix.measured_at > position.measured_at || fix.vehicle === VehicleId(9)"))
    expanded = variant("rights", edited.replace(".{ measured_at, point }", ".{ measured_at, point, confirmed }")
                       .replace("            position.measured_at", """            if (fix.vehicle === VehicleId(777)) { position.confirmed = 1; }
            position.measured_at"""))
    incompatible = variant("incompatible", edited
        .replace("record Coordinates { x: i64, y: i64 }", "record Coordinates { x: i64 }")
        .replace("Coordinates { x: fix.point.x, y: fix.point.y }", "Coordinates { x: fix.point.x }")
        .replace("Coordinates { x: 0, y: 0 }", "Coordinates { x: 0 }"))
    changed_observation = variant("observation", edited.replace("trace.observe(PositionView { vehicle: input.vehicle,",
        "trace.observe(PositionView { vehicle: VehicleId(8),"))

    target = profile[profile.index("--target") + 1] if "--target" in profile else None
    runner = profile[profile.index("--runner") + 1] if "--runner" in profile else None
    target_args = ["--target", target] if target else []
    release_args = ["--release"] if "--release" in profile else []
    executable = work / ("emit.exe" if target == "x86_64-pc-windows-msvc" else "emit")
    run([compiler, baseline, "-o", executable, *target_args, *release_args])
    trace = work / "positions.ailtr"
    trace.write_bytes(run([*([runner] if runner else []), executable, "--emit"]))
    empty = work / "empty.ailtr"
    empty.touch()
    env = {**os.environ, "AILAC": str(compiler)}
    baseline_id = run([launch, "compare", "--intent-baseline", baseline, *target_args], env=env).decode().strip()
    contract = {
        "version": 1,
        "baseline": baseline_id,
        "rules": [{
            "transition": "transport.aila::accept_fix",
            "schema": "state-demo.fix",
            "when": {"equal": [{"input": "measured_at"}, {"before": {
                "state": "transport.aila::Latest", "key": {"input": "vehicle"}, "field": "measured_at"}}]},
            "changes": [{"state": "transport.aila::Latest", "key": {"literal": 7}, "fields": ["point"]}],
            "properties": [{"name": "equal_time_keeps_point", "revision": baseline_id}],
        }],
    }
    path = work / "intent.json"

    def compare(candidate, status=0, trace_file=trace, intent=contract, flags=()):
        path.write_text(json.dumps(intent))
        return json.loads(run([launch, "compare", "--json", baseline, candidate, trace_file,
                               "--intent", path, *profile, *flags], status, env=env))

    allowed = compare(corrected)
    assert allowed["outcome"] == "satisfied" and allowed["matchedEvents"] == 1, allowed
    assert allowed["baselineRevision"] == baseline_id and allowed["candidateRevision"] != baseline_id, allowed
    assert [(item["event"], item["key"], item["field"]) for item in allowed["allowedDifferences"]] == [(2, 7, "point.x")], allowed
    old = next(item for item in allowed["properties"] if item["status"] == "violated")
    assert old["event"] == 2 and old["name"] == "equal_time_keeps_point" and old["covered"], allowed
    assert any(item["event"] == 2 and item["status"] == "passed" and item["name"] == "nonnegative_time"
               for item in allowed["properties"]), allowed

    prefix = work / "counterexample.ailtr"
    rejected = compare(bad, 1, flags=("--prefix", prefix))
    difference = rejected["firstDifference"]
    assert (difference["event"], difference["key"], difference["field"]) == (5, 9, "measured_at"), rejected
    assert (difference["baseline"], difference["candidate"]) == (20, 19), rejected
    assert prefix.read_bytes() == trace.read_bytes()[:difference["prefixBytes"]]
    assert compare(bad, 1, trace_file=prefix)["firstDifference"] == difference

    checked = compare(corrected, trace_file=empty)
    assert checked["outcome"] == "satisfied" and checked["matchedEvents"] == 0, checked
    strict = compare(corrected, 1, trace_file=empty, flags=("--require-intent-match",))
    assert strict["requiredMatchMissing"] and strict["matchedEvents"] == 0, strict

    for stream in (empty, trace):
        denied = compare(expanded, 1, trace_file=stream)
        added, = denied["rights"]["added"]
        assert added["field"] == "confirmed" and added["key"] == "$1.vehicle" and not added["covered"], denied
        amended = copy.deepcopy(contract)
        amended["grantAdditions"] = [{name: value for name, value in added.items() if name != "covered"}]
        accepted = compare(expanded, trace_file=stream, intent=amended)
        assert accepted["rights"]["added"][0]["covered"], accepted

    undeclared = copy.deepcopy(contract)
    del undeclared["rules"][0]["properties"]
    denied = compare(corrected, 1, intent=undeclared)
    assert not denied["propertyDeclarationsRemoved"][0]["covered"], denied
    assert any(item["status"] == "violated" and not item["covered"] for item in denied["properties"]), denied
    unchecked = compare(incompatible, 2)
    assert any(item["status"] == "unchecked" for item in unchecked["properties"]), unchecked

    observed = compare(changed_observation, 1)
    assert observed["firstDifference"]["kind"] == "observation", observed
    assert observed["firstDifference"]["schema"] == "state-demo.position", observed

    covered_observation = variant("covered-observation", edited.replace("vehicle: input.vehicle, measured_at",
        "vehicle: seenVehicle, measured_at").replace("        trace.observe(PositionView {", """        let seenVehicle = input.vehicle;
        if (input.point.x === 99) { seenVehicle = VehicleId(8); }
        trace.observe(PositionView {"""))
    amended = copy.deepcopy(contract)
    amended["rules"][0]["observations"] = [{"schema": "state-demo.position", "revision": 1, "fields": ["vehicle"]}]
    observed = compare(covered_observation, intent=amended)
    assert observed["matchedEvents"] == 1, observed
    assert any(item["kind"] == "observation" and item["field"] == "vehicle" and item["event"] == 2
               for item in observed["allowedDifferences"]), observed

    for expected in ("baseline revision mismatch", "unknown field", "incompatible equality operands"):
        invalid = copy.deepcopy(contract)
        if expected == "baseline revision mismatch":
            invalid["baseline"] = "0" * 64
        else:
            invalid["rules"][0]["when"]["equal"][0]["input"] = "typo" if expected == "unknown field" else "vehicle"
        error = compare(corrected, 2, trace_file=work / "missing.ailtr", intent=invalid)
        assert expected in error["error"]["message"], error

print("Edit intent GPS acceptance passed.")
