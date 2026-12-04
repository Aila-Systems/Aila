#!/usr/bin/env python3
"""Verify MySQL-specific conversion, cursor and transaction behavior."""

import os
import sys
from pathlib import Path

from wire import (
    BEGIN, BIND_OR_TYPE, BLOB, CAPACITY, CLOSE, CONSTRAINT, EXECUTE, FINISH, INTEGER, INVALID,
    NEXT, OPEN, PREPARE, QUERY, RELEASE, ROLLBACK, TEXT, UNSUPPORTED, configure, integer,
    load_adapter, span, statement, values,
)


def start_query(call, session, sql, *parameters):
    handle = integer(call(PREPARE, session, payload=span(sql)))
    call(QUERY, session, handle, bytes([1]) + values(*parameters))
    return handle


def finish_query(call, session, handle):
    call(FINISH, session, handle)
    call(RELEASE, session, handle)


def check_values(call, session):
    statement(call, session, b"DROP TABLE IF EXISTS aila_mysql_values")
    statement(
        call, session,
        b"CREATE TABLE aila_mysql_values ("
        b"id INT PRIMARY KEY, title TEXT NOT NULL, payload MEDIUMBLOB NOT NULL) "
        b"ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4",
    )
    insert = integer(call(PREPARE, session, payload=span(b"INSERT INTO aila_mysql_values VALUES (?, ?, ?)")))
    binary = bytes(range(256)) * 384
    title = "кошка 🐈".encode()
    bound = values((INTEGER, 1), (TEXT, title), (BLOB, binary))
    assert integer(call(EXECUTE, session, insert, bound)) == 1
    conflict = call(EXECUTE, session, insert, bound, status=CONSTRAINT)
    assert conflict[0] == 1 and integer(conflict[1:9]) == 1062 and conflict[9:] == span(b"23000")
    assert integer(call(EXECUTE, session, insert, values((INTEGER, 2), (TEXT, b""), (BLOB, b"")))) == 1
    call(RELEASE, session, insert)
    edit = b"UPDATE aila_mysql_values SET title = ? WHERE id = ?"
    assert integer(statement(call, session, edit, (TEXT, title), (INTEGER, 1))) == 0
    assert integer(statement(call, session, edit, (TEXT, b"changed"), (INTEGER, 2))) == 1
    ordered = b"SELECT title, payload FROM aila_mysql_values ORDER BY id"
    read = start_query(call, session, ordered)
    call(NEXT, session, read, capacity=64, status=CAPACITY)
    finish_query(call, session, read)
    read = start_query(call, session, ordered)
    assert call(NEXT, session, read, capacity=128 * 1024) == values((TEXT, title), (BLOB, binary))
    assert call(NEXT, session, read) == values((TEXT, b"changed"), (BLOB, b""))
    assert call(NEXT, session, read) == b""
    finish_query(call, session, read)

    read = start_query(call, session, b"SELECT CAST(9223372036854775808 AS UNSIGNED)")
    call(NEXT, session, read, status=BIND_OR_TYPE)
    finish_query(call, session, read)
    read = start_query(call, session, b"SELECT CAST(1.25 AS DECIMAL(5,2))")
    call(NEXT, session, read, status=BIND_OR_TYPE)
    finish_query(call, session, read)
    statement(call, session, b"DROP TABLE aila_mysql_values")


def check_transaction(call, config, session):
    statement(call, session, b"DROP TABLE IF EXISTS aila_mysql_state")
    statement(call, session, b"CREATE TABLE aila_mysql_state (id INT PRIMARY KEY) ENGINE=InnoDB")
    call(BEGIN, session)
    call(BEGIN, session, status=INVALID)
    call(PREPARE, session, payload=span(b"/* ordinary comment */ BEGIN"), status=INVALID)
    call(PREPARE, session, payload=span(b"/*!80000 COMMIT */"), status=UNSUPPORTED)
    insert = b"INSERT INTO aila_mysql_state VALUES (?)"
    assert integer(statement(call, session, insert, (INTEGER, 1))) == 1
    call(PREPARE, session, payload=span(b"CREATE TABLE aila_mysql_ddl (id INT)"), status=UNSUPPORTED)
    call(ROLLBACK, session)
    read = start_query(call, session, b"SELECT id FROM aila_mysql_state")
    assert call(NEXT, session, read) == b""
    finish_query(call, session, read)
    call(PREPARE, session, payload=span(b"SELECT * FROM aila_mysql_ddl"), status=BIND_OR_TYPE)

    call(BEGIN, session)
    assert integer(statement(call, session, insert, (INTEGER, 2))) == 1
    read = start_query(call, session, b"SELECT id FROM aila_mysql_state")
    assert call(NEXT, session, read) == values((INTEGER, 2))
    call(CLOSE, session)
    session = integer(call(OPEN, payload=config))
    read = start_query(call, session, b"SELECT id FROM aila_mysql_state")
    assert call(NEXT, session, read) == b""
    finish_query(call, session, read)
    statement(call, session, b"DROP TABLE aila_mysql_state")
    call(CLOSE, session)


if __name__ == "__main__":
    adapter, host, port, database, user, password, certificate = sys.argv[1:]
    call = load_adapter(adapter)
    config = configure(os.fsencode(database), os.fsencode(host), int(port), os.fsencode(user),
                       Path(password).read_bytes(), os.fsencode(certificate), verified=True, connect_timeout=3000)
    session = integer(call(OPEN, payload=config))
    check_values(call, session)
    check_transaction(call, config, session)
    print("PASS MySQL utf8mb4, complete binary rows, affected rows and InnoDB rollback")
