"""Check persisted explanations and comparison channels through the CLI."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


root = Path(__file__).resolve().parents[1]
example = root / "examples/maybe"
compiler = Path(sys.argv[1]).resolve()
launcher = Path(os.environ.get("AILA_COMPARE_TEST_CLI", root / "native/aila")).resolve()
env = {**os.environ, "AILAC": str(compiler)}
profile = sys.argv[2:]


def run(command, code=0, **kwargs):
    result = subprocess.run(command, capture_output=True, timeout=120, env=env, **kwargs)
    assert result.returncode == code, result
    return result.stdout


with tempfile.TemporaryDirectory(prefix="aila-explanation-check-") as directory:
    work = Path(directory)
    source = example / "replay-decisions.aila"
    writer = work / "emit"
    replay = work / "replay"
    run([compiler, example / "emit-invite-trace.aila", "-o", writer, *profile])
    run([compiler, source, "-o", replay, *profile])
    input_data = run([writer])
    trace = work / "input.ailtr"
    trace.write_bytes(input_data)
    recorded = work / "decisions.ailtr"
    recorded.write_bytes(run([replay], input=input_data))

    def explain(entry, *options, status=0):
        return json.loads(run([launcher, "explain", entry, "--json", *options, *profile], status))

    row, = explain(recorded, "--offer", "42", "--event", "4")["decisions"]
    assert row["forecast"] == "Yes" and row["actual"] == "Missing" and row["reason"] == "PopAffinity", row
    assert row["waiting"] == [{"fact": "reply", "offer": "42", "author": "2", "authorName": "Лина"}], row
    assert {"store": "Replies", "key": "42", "present": False} in row["reads"], row
    assert explain(trace, "--source", source, "--offer", "42", "--event", "4")["decisions"] == [row]
    rendered = run([launcher, "explain", recorded, "--offer", "42", "--event", "4", *profile]).decode()
    assert "Forecast Yes" in rendered and "PopAffinity" in rendered and "Лина" in rendered, rendered
    duplicate = explain(recorded, "--offer", "42", "--event", "7")["decisions"]
    assert len(duplicate) == 2 and duplicate[0] == duplicate[1], duplicate
    withdrawn, = explain(recorded, "--offer", "42", "--event", "8")["decisions"]
    assert withdrawn["forecast"] == "Missing" and withdrawn["actual"] == "No" and not withdrawn["waiting"], withdrawn
    assert explain(trace, status=2)["outcome"] == "unavailable"

    candidate = work / "candidate"
    shutil.copytree(example / "src", candidate / "src")
    target = candidate / source.name
    target.write_bytes(source.read_bytes())
    policy = candidate / "src/offers.aila"
    original = policy.read_text()
    policy.write_text(original.replace("reason: Reason.PopAffinity", "reason: Reason.FixedRejection"))
    command = [launcher, "compare", "--json", source, target, trace, "--channel"]
    assert json.loads(run([*command, "values", *profile]))["outcome"] == "same"
    comparison = json.loads(run([*command, "explanations", *profile], 1))
    first = comparison["firstDifference"]
    assert first["event"] == 4, comparison
    assert first["baseline"]["decisions"][0]["reason"] == "PopAffinity", comparison
    assert first["candidate"]["decisions"][0]["reason"] == "FixedRejection", comparison

print("Decision explanation trace, values channel and explanation channel verified.")
