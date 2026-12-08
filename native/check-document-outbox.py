"""Check the typed posting, intent comparison and incident replay."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


root = Path(__file__).resolve().parents[1]
example = root / "examples/document-outbox"
compiler = Path(sys.argv[1]).resolve()
launcher = Path(os.environ.get("AILA_COMPARE_TEST_CLI", root / "native/aila")).resolve()
env = {**os.environ, "AILAC": str(compiler)}
profile = sys.argv[2:]


def run(command, status=0, **kwargs):
    result = subprocess.run(command, capture_output=True, timeout=120, env=env, **kwargs)
    assert result.returncode == status, result
    return result.stdout


with tempfile.TemporaryDirectory(prefix="aila-outbox-check-") as directory:
    work = Path(directory)
    source = example / "src/main.aila"
    writer = work / "emit"
    run([compiler, example / "emit-trace.aila", "-o", writer, *profile])
    trace = work / "document.ailtr"
    trace.write_bytes(run([writer]))
    test = work / "posting"
    run([compiler, example / "tests/posting.aila", "-o", test, *profile])
    run([test])
    observed = work / "observe"
    run([compiler, "--transition-report", "--replay-data", source, "-o", observed, *profile])
    execution = subprocess.run([observed], input=trace.read_bytes(), capture_output=True, timeout=20)
    assert execution.returncode == 0, execution
    recorded = execution.stderr.decode()
    assert "outbox.document.approval" in recorded and "{document=42, author=2}" in recorded, recorded

    def variant(name, text):
        folder = work / name
        shutil.copytree(source.parent, folder)
        (folder / "documents.aila").write_text(text)
        return folder / source.name

    def compare(candidate, *options, status=0):
        return json.loads(run([launcher, "compare", "--json", source, candidate, trace, *options, *profile], status))

    text = (example / "src/documents.aila").read_text()
    edited = text.replace("recipient: input.recipient,", "recipient: RecipientId(6),")
    more = edited.replace("trace.observe(Outbox[input.operation]);", """trace.observe(Outbox[input.operation]);
                trace.observe(SendNotice { key: OperationId(100), document: input.document, recipient: input.recipient,
                    content: NoticeContent { warehouse: input.warehouse, units: input.units } });""")
    wrong = variant("wrong", more)
    report = compare(wrong, "--channel", "intents", status=1)
    first = report["firstDifference"]
    assert first["event"] == 4, report
    assert [(item["kind"], item["key"]) for item in first["changes"]] == [("recipient", "42"), ("extra", "100")], report
    assert first["changes"][0]["baseline"] == 5 and first["changes"][0]["candidate"] == 6, report
    order = more.replace("trace.observe(Outbox[input.operation]);\n                ", "").replace(
        "units: input.units } }); }", "units: input.units } }); trace.observe(Outbox[input.operation]); }")
    reversed_source = variant("reversed", order)
    reordered = json.loads(run([launcher, "compare", "--json", wrong, reversed_source, trace,
                                "--channel", "intents", *profile]))
    assert reordered["outcome"] == "same", reordered

    revision = run([launcher, "compare", "--intent-baseline", source]).decode().strip()
    intent = work / "intent.json"
    contract = {
        "version": 1,
        "baseline": revision,
        "rules": [{
            "transition": "documents.aila::post",
            "schema": "outbox.document.command",
            "when": {"equal": [{"input": "document"}, {"literal": 42}]},
            "changes": [{"state": "documents.aila::Outbox", "key": {"input": "operation"}, "fields": ["recipient"]}],
            "observations": [{"schema": "outbox.intent.send-notice", "revision": 1, "fields": ["recipient"]}],
        }],
    }
    intent.write_text(json.dumps(contract))
    permitted = variant("permitted", text.replace("    Outbox.insert(input.operation, proposal);",
        """    Outbox.insert(input.operation, SendNotice { key: proposal.key, document: proposal.document,
        recipient: RecipientId(6), content: proposal.content });""").replace(
        "if (Outbox[input.operation] === proposal)", """if (proposal.recipient === RecipientId(5) &&
            Outbox[input.operation] === SendNotice { key: proposal.key, document: proposal.document,
                recipient: RecipientId(6), content: proposal.content })"""))
    accepted = compare(permitted, "--intent", intent)
    assert accepted["outcome"] == "satisfied" and accepted["matchedEvents"] == 1, accepted
    assert all(item["status"] == "passed" for item in accepted["properties"]), accepted

    invalid_stock = text.replace("if (Outbox[input.operation] === proposal) { return Posting.Duplicate; }",
        """if (Outbox[input.operation] === proposal) {
            change Stock[input.warehouse] as draft { draft.units = draft.units - input.units; }
            return Posting.Duplicate;
        }""")
    invalid_stock = invalid_stock.replace(
        "property duplicate_keeps_stock on post(input)\n    given before.Outbox.has(input.operation) && before.Stock.has(input.warehouse)\n    require after.Stock[input.warehouse].units === before.Stock[input.warehouse].units;",
        """property duplicate_keeps_stock on post(input)
    require after.Stock.has(input.warehouse);""")
    broken = variant("double-debit", invalid_stock)
    rejected = compare(broken, "--intent", intent, status=1)
    difference = rejected["firstDifference"]
    assert difference["event"] == 5 and difference["input"]["document"] == 42 and difference["key"] == 7, rejected
    assert any(item["name"] == "duplicate_keeps_stock" and item["status"] == "violated" for item in rejected["properties"])
    shorter = work / "shorter.ailtr"
    reduced = json.loads(run([launcher, "reduce", source, broken, trace, "--intent", intent,
                             "--output", shorter, "--json", *profile]))
    assert reduced["finalFrames"] == 3 and reduced["failure"]["key"] == 7, reduced
    replayed = json.loads(run(reduced["replay"]["argv"], 1))
    assert replayed["firstDifference"]["key"] == 7, replayed

print("Typed posting, outbox intent comparison and document counterexample verified.")
