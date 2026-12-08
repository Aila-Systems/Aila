"""Check the compiler's typed input, transition contracts and state snapshots."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
COMPILER = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "target/native/ailac").resolve()
EXAMPLE = ROOT / "examples/state-transport"
TRACE = (EXAMPLE / "fixtures/positions.ailtr").read_bytes()


def run(args, **options):
    return subprocess.run(args, capture_output=True, check=True, timeout=30, **options)


def model(source):
    return [json.loads(line) for line in run([COMPILER, "--replay-model", source]).stdout.splitlines()]


with tempfile.TemporaryDirectory(prefix="aila replay model ") as temporary:
    directory = Path(temporary)
    source = EXAMPLE / "src/main.aila"
    rows = model(source)
    assert rows[0] == {"kind": "replay-model", "version": 1}
    states = {(row["unit"], row["name"]): row for row in rows if row["kind"] == "state"}
    latest = states["transport.aila", "Latest"]
    records = {row["name"]: row for row in rows if row["kind"] == "record"}
    event = records["Fix"]
    fields = {field["name"]: field for field in event["fields"]}
    assert (event["schema"], event["revision"], fields["measured_at"]["number"]) == ("state-demo.fix", 1, 2)
    assert latest["key"] == fields["vehicle"]["type"]
    assert fields["measured_at"]["type"]["identity"]["name"] == "MeasuredAt"
    assert fields["point"]["type"]["identity"]["name"] == "Point"
    transition = next(row for row in rows if row["kind"] == "transition")
    assert (transition["unit"], transition["name"]) == ("transport.aila", "accept_fix")
    assert transition["parameters"][0]["type"]["identity"]["name"] == "Fix"
    assert {tuple(sorted(right.items())) for right in transition["grants"]} == {
        tuple(sorted({**common, **extra}.items()))
        for common in [{"unit": "transport.aila", "state": "Latest", "key": "$1.vehicle"}]
        for extra in [{"operation": "reads"}, {"operation": "writes", "field": "measured_at"},
                      {"operation": "writes", "field": "point"}]
    }
    assert transition["properties"] == ["equal_time_keeps_point"]

    moved = directory / "перенос"
    shutil.copytree(source.parent, moved)
    assert model(moved / source.name) == rows
    standalone = directory / "entry.aila"
    standalone.write_text(
        "id Key; record Value { number: i64 } state Entries[Key]: Value;\n"
        "transition put(key: Key) inserts Entries[key] { Entries.insert(key, Value { number: 1 }); }\n"
        "put(Key(7));\n",
        encoding="utf-8",
    )
    entry_rows = model(standalone)
    entry_transition = next(row for row in entry_rows if row["kind"] == "transition")
    assert entry_transition["grants"] == [{"operation": "inserts", "state": "Entries", "unit": "", "key": "$1"}]

    for flags in ([], ["--release"]):
        program = directory / "replay"
        run([COMPILER, "--transition-report", *flags, source, "-o", program])
        ordinary = run([program], input=TRACE)
        assert b"AILINPUT" not in ordinary.stderr and b"\tbefore\t" not in ordinary.stderr

        run([COMPILER, "--transition-report", "--replay-data", *flags, source, "-o", program])
        detailed = run([program], input=TRACE)
        assert detailed.stdout == ordinary.stdout
        records = [line.split(b"\t") for line in detailed.stderr.splitlines()]
        input_row, = [line for line in records if line[:2] == [b"AILINPUT", b"2"]]
        before_row, = [line for line in records if line[0:2] == [b"AILSTATE", b"2"] and line[5] == b"before"]
        assert input_row[4:] == [b"state-demo.fix", b"1", b"{vehicle=7, measured_at=10, point={x=99, y=1}}"]
        assert before_row[6:] == [b"transport.aila::Latest", b"Position", b"0", b"7", b"2", b"[0,10,[70,1]]"]
        assert input_row[2] == before_row[2] and before_row[4] == b"transport.aila::accept_fix"
        assert not any(line[0:2] == [b"AILSTATE", b"2"] and line[5] == b"delta" for line in records)
        invalid_flags = subprocess.run([COMPILER, "--replay-data", source, "-o", program], capture_output=True)
        assert invalid_flags.returncode != 0

print("PASS replay model and typed event/state snapshots")
