"""Verify the SQLite posting and lease contract against independent processes."""

from contextlib import closing
from pathlib import Path
import select
import sqlite3
import subprocess
import sys
import tempfile


directory = Path(__file__).resolve().parent / "sqlite"
program = Path(sys.argv[1]).resolve()


def initialize(path, schema):
    with closing(sqlite3.connect(path)) as db:
        db.executescript((directory / schema).read_text())


def sql(path, statement):
    with closing(sqlite3.connect(path)) as db:
        with db:
            return db.execute(statement).fetchall()


def crashed(args, checkpoint):
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        try:
            assert select.select([child.stdout], [], [], 10)[0], "worker did not reach crash checkpoint"
            assert child.stdout.readline() == checkpoint, child.stderr.read()
        finally:
            child.kill()
            child.communicate(timeout=10)
        assert child.returncode == -9


def run(args, status=0):
    result = subprocess.run(args, capture_output=True, timeout=20)
    assert result.returncode == status, result
    return result.stdout


with tempfile.TemporaryDirectory(prefix="aila-sqlite-outbox-") as work:
    ledger = Path(work) / "ledger.sqlite"
    receiver = Path(work) / "receiver.sqlite"
    initialize(ledger, "schema.sql")
    initialize(receiver, "receiver.sql")
    sql(ledger, "INSERT INTO documents VALUES (42,7,3,2,1,0),(43,7,2,2,1,0)")
    sql(ledger, "INSERT INTO stock VALUES (7,10)")

    def posting(operation, document, units, recipient=5, mode="post"):
        return [program, ledger, mode, str(operation), str(document), "7", str(units), str(recipient)]

    def deliver(now, mode="deliver"):
        return [program, ledger, mode, receiver, str(now), "10"]

    def snapshot():
        return (sql(ledger, "SELECT id,posted FROM documents ORDER BY id"),
                sql(ledger, "SELECT units FROM stock WHERE id=7"),
                sql(ledger, "SELECT operation,recipient FROM outbox ORDER BY operation"))

    before = snapshot()
    crashed(posting(42, 42, 3, mode="crash-before-commit"), b"staged\n")
    assert snapshot() == before

    sql(ledger, "CREATE TRIGGER reject_storage BEFORE UPDATE ON stock BEGIN SELECT RAISE(FAIL,'storage conflict'); END")
    run(posting(42, 42, 3), status=2)
    assert snapshot() == before
    sql(ledger, "DROP TRIGGER reject_storage")
    assert run(posting(42, 42, 3)) == b"posted\n"
    assert run(posting(42, 42, 3)) == b"duplicate\n"
    conflict = subprocess.run(posting(42, 42, 3, 6), capture_output=True, timeout=20)
    assert conflict.returncode == 2 and b"operation key belongs to a different notice" in conflict.stderr, conflict
    assert snapshot() == ([(42, 1), (43, 0)], [(7,)], [(42, 5)])

    crashed(deliver(100, mode="crash-after-send"), b"sent\n")
    assert sql(ledger, "SELECT delivered,attempts,lease_until FROM outbox WHERE operation=42") == [(0, 1, 110)]
    assert sql(receiver, "SELECT operation,attempt FROM attempts") == [(42, 1)]
    assert run(deliver(109)) == b"empty\n"
    assert run(deliver(110)) == b"delivered\n"
    assert sql(ledger, "SELECT delivered,attempts FROM outbox WHERE operation=42") == [(1, 2)]
    assert sql(receiver, "SELECT operation,attempt FROM attempts ORDER BY attempt") == [(42, 1), (42, 2)]
    assert sql(receiver, "SELECT operation,document,warehouse,units,recipient FROM received") == [(42, 42, 7, 3, 5)]
    assert snapshot() == ([(42, 1), (43, 0)], [(7,)], [(42, 5)])

    assert run(posting(43, 43, 3)) == b"refused\n"
    assert snapshot() == ([(42, 1), (43, 0)], [(7,)], [(42, 5)])
    with subprocess.Popen(posting(43, 43, 2), stdout=subprocess.PIPE, stderr=subprocess.PIPE) as first, \
         subprocess.Popen(posting(43, 43, 2), stdout=subprocess.PIPE, stderr=subprocess.PIPE) as second:
        outputs = []
        for writer in (first, second):
            stdout, stderr = writer.communicate(timeout=20)
            assert writer.returncode == 0, (writer.returncode, stderr)
            outputs.append(stdout)
        assert sorted(outputs) == [b"duplicate\n", b"posted\n"], outputs
    with subprocess.Popen(deliver(120), stdout=subprocess.PIPE, stderr=subprocess.PIPE) as first, \
         subprocess.Popen(deliver(120), stdout=subprocess.PIPE, stderr=subprocess.PIPE) as second:
        outputs = []
        for worker in (first, second):
            stdout, stderr = worker.communicate(timeout=20)
            assert worker.returncode == 0, (worker.returncode, stderr)
            outputs.append(stdout)
        assert sorted(outputs) == [b"delivered\n", b"empty\n"], outputs
    assert sql(receiver, "SELECT operation,attempt FROM attempts WHERE operation=43") == [(43, 1)]
    assert sql(ledger, "SELECT posted FROM documents WHERE id=43") == [(1,)]
    assert sql(ledger, "SELECT units FROM stock WHERE id=7") == [(5,)]
    assert sql(ledger, "SELECT delivered,attempts FROM outbox WHERE operation=43") == [(1, 1)]
    # A distinct business operation can notify another recipient about the
    # same document without consuming stock a second time.
    sql(ledger, "INSERT INTO outbox(operation,document,warehouse,units,recipient) VALUES (44,42,7,3,6)")
    assert run(deliver(130)) == b"delivered\n"
    assert sql(receiver, "SELECT operation,recipient FROM received WHERE document=42 ORDER BY operation") == [(42, 5), (44, 6)]
    assert sql(ledger, "SELECT units FROM stock WHERE id=7") == [(5,)]

print("SQLite posting, crash recovery, lease competition and recipient deduplication verified.")
