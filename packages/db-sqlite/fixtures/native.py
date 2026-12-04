#!/usr/bin/env python3
"""Exercise SQLite-specific behavior at the named adapter boundary."""

import ctypes
import sqlite3
import struct
import sys
import time
from pathlib import Path


OPEN, CLOSE, BEGIN, COMMIT, ROLLBACK, PREPARE, RELEASE, EXECUTE, QUERY, NEXT, FINISH = range(1, 12)
SUCCESS, CONSTRAINT, BIND_OR_TYPE, BUSY, UNSUPPORTED, CLOSED, INVALID, CAPACITY = 0, 4, 5, 6, 7, 8, 9, 11
NULL, BOOL, INTEGER, FLOAT, TEXT, BLOB = range(6)


def span(value):
    return struct.pack("<I", len(value)) + value


def values(*cells):
    output = struct.pack("<I", len(cells))
    for kind, value in cells:
        output += bytes([kind])
        if kind == BOOL:
            output += bytes([value])
        elif kind == INTEGER:
            output += struct.pack("<q", value)
        elif kind == FLOAT:
            output += struct.pack("<d", value)
        elif kind in (TEXT, BLOB):
            output += span(value)
    return output


def load_adapter(path):
    adapter = ctypes.CDLL(path).aila_bytes_v1
    adapter.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
    adapter.restype = ctypes.c_int64

    def call(operation, session=0, statement=0, payload=b"", capacity=32, status=SUCCESS):
        data = struct.pack("<BBqq", 0x44, operation, session, statement) + payload
        output = ctypes.create_string_buffer(capacity)
        size = adapter(data, len(data), output, capacity)
        assert 0 < size <= capacity, (operation, size)
        reply = output.raw[:size]
        assert reply[0] == status, (operation, session, statement, reply)
        return reply[1:]

    return call


def integer(data):
    return struct.unpack("<q", data)[0]


def configure(database):
    return struct.pack("<Bqqq", 0, 0, 0, 0) + span(database) + 4 * span(b"")


def statement(call, session, sql, *parameters, status=SUCCESS):
    handle = integer(call(PREPARE, session, payload=span(sql)))
    result = call(EXECUTE, session, handle, values(*parameters), status=status)
    call(RELEASE, session, handle)
    return result


def check_file(call, filename):
    session = integer(call(OPEN, payload=configure(bytes(filename))))
    other = integer(call(OPEN, payload=configure(bytes(filename))))
    assert session != other
    assert integer(statement(call, session, b"CREATE TABLE parent (id INTEGER PRIMARY KEY)")) == 0
    assert integer(statement(call, session, b"CREATE TABLE child (parent INTEGER REFERENCES parent(id))")) == 0
    error = statement(call, session, b"INSERT INTO child VALUES (?)", (INTEGER, 1), status=CONSTRAINT)
    assert error[0] == 1 and integer(error[1:9]) == sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY
    call(PREPARE, session, payload=span(b"PRAGMA foreign_keys=OFF"), status=UNSUPPORTED)
    call(BEGIN, session)
    call(BEGIN, session, status=INVALID)
    call(PREPARE, session, payload=span(b"BEGIN"), status=INVALID)
    assert integer(statement(call, session, b"INSERT INTO parent VALUES (?)", (INTEGER, 1))) == 1
    before = time.monotonic()
    statement(call, other, b"INSERT INTO parent VALUES (?)", (INTEGER, 2), status=BUSY)
    assert time.monotonic() - before >= 0.3
    call(COMMIT, session)
    assert integer(statement(call, other, b"INSERT INTO child VALUES (?)", (INTEGER, 1))) == 1
    call(BEGIN, session)
    assert integer(statement(call, session, b"INSERT INTO parent VALUES (?)", (INTEGER, 3))) == 1
    call(CLOSE, session)
    call(CLOSE, session, status=CLOSED)
    call(CLOSE, other)
    with sqlite3.connect(filename) as database:
        assert database.execute("SELECT id FROM parent ORDER BY id").fetchall() == [(1,)]
        assert database.execute("SELECT parent FROM child").fetchall() == [(1,)]


def check_memory(call):
    session = integer(call(OPEN, payload=configure(b":memory:")))
    create = b"CREATE TABLE typed (flag BOOLEAN, number REAL, label TEXT, payload BLOB, absent TEXT)"
    assert integer(statement(call, session, create)) == 0
    append = integer(call(PREPARE, session, payload=span(b"INSERT INTO typed VALUES (?, ?, ?, ?, ?)")))
    first = ((BOOL, True), (FLOAT, 1.25), (TEXT, b""), (BLOB, b""), (NULL, None))
    second = ((BOOL, False), (FLOAT, 2.5), (TEXT, "кошка 🐈".encode()), (BLOB, bytes((0, 255)) * 40_000), (NULL, None))
    assert integer(call(EXECUTE, session, append, values(*first))) == 1
    call(EXECUTE, session, append, values((FLOAT, float("nan")), *second[1:]), status=BIND_OR_TYPE)
    assert integer(call(EXECUTE, session, append, values(*second))) == 1
    call(RELEASE, session, append)
    call(EXECUTE, session, append, values(*second), status=CLOSED)
    assert integer(statement(call, session, b"CREATE TABLE empty (k INTEGER); -- schema")) == 0
    call(PREPARE, session, payload=span(b"SELECT 1; SELECT 2"), status=BIND_OR_TYPE)

    read = integer(call(PREPARE, session, payload=span(b"SELECT * FROM typed ORDER BY rowid")))
    call(QUERY, session, read, bytes([2]) + values(), status=UNSUPPORTED)
    call(NEXT, session, read, status=INVALID)
    call(QUERY, session, read, bytes([1]) + values())
    call(PREPARE, session, payload=span(b"SELECT 1"), status=INVALID)
    assert call(NEXT, session, read, capacity=200_000) == values(*first)
    call(NEXT, session, read, capacity=64, status=CAPACITY)
    call(FINISH, session, read)
    call(QUERY, session, read, bytes([1]) + values())
    assert call(NEXT, session, read, capacity=200_000) == values(*first)
    assert call(NEXT, session, read, capacity=200_000) == values(*second)
    assert call(NEXT, session, read, capacity=200_000) == b""
    call(FINISH, session, read)
    call(QUERY, session, read, bytes([1]) + values())
    call(FINISH, session, read)
    call(RELEASE, session, read)

    call(BEGIN, session)
    statement(call, session, b"CREATE UNIQUE INDEX unique_label ON typed(label)")
    statement(call, session, b"INSERT OR ROLLBACK INTO typed VALUES (?, ?, ?, ?, ?)", *first, status=CONSTRAINT)
    call(COMMIT, session, status=INVALID)
    call(PREPARE, session, payload=span(b"SELECT 1"), status=INVALID)
    call(ROLLBACK, session)
    assert integer(statement(call, session, b"CREATE UNIQUE INDEX unique_label ON typed(label)")) == 0
    statement(call, session, b"CREATE TABLE p (k INTEGER PRIMARY KEY)")
    statement(call, session, b"CREATE TABLE c (k INTEGER REFERENCES p(k) ON DELETE CASCADE)")
    assert integer(statement(call, session, b"INSERT INTO p VALUES (1), (2)")) == 2
    assert integer(statement(call, session, b"INSERT INTO c VALUES (1), (2)")) == 2
    assert integer(statement(call, session, b"DROP TABLE p")) == 0
    call(CLOSE, session)


if __name__ == "__main__":
    adapter = load_adapter(sys.argv[1])
    check_file(adapter, Path(sys.argv[2]))
    check_memory(adapter)
    print("PASS SQLite native file, busy timeout, foreign keys, typed rows and cursor recovery")
