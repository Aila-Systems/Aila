#!/usr/bin/env python3
"""Verify libpq SQLSTATE, statement cleanup and streaming on a dedicated test database."""

import os
import sys

from wire import (
    BEGIN, BIND_OR_TYPE, CLOSE, COMMIT, CONSTRAINT, EXECUTE, FINISH, INTEGER, INVALID,
    NEXT, OPEN, PREPARE, QUERY, RELEASE, ROLLBACK, UNSUPPORTED, configure, integer,
    load_adapter, span, statement, values,
)


def start_query(call, session, sql, *parameters):
    handle = integer(call(PREPARE, session, payload=span(sql)))
    call(QUERY, session, handle, bytes([1]) + values(*parameters))
    return handle


def finish_query(call, session, handle):
    call(FINISH, session, handle)
    call(RELEASE, session, handle)


def check_transaction(call, session):
    statement(call, session, b"DROP TABLE IF EXISTS aila_postgres_state")
    statement(call, session, b"CREATE TABLE aila_postgres_state (id INTEGER PRIMARY KEY)")
    call(BEGIN, session)
    call(PREPARE, session, payload=span(b"/* outer /* nested */ outer */ ; BEGIN"), status=INVALID)
    insert = integer(call(PREPARE, session, payload=span(b"INSERT INTO aila_postgres_state VALUES ($1)")))
    assert integer(call(EXECUTE, session, insert, values((INTEGER, 1)))) == 1
    duplicate = call(EXECUTE, session, insert, values((INTEGER, 1)), status=CONSTRAINT)
    assert duplicate == bytes([0]) + span(b"23505")
    call(RELEASE, session, insert)
    call(PREPARE, session, payload=span(b"SELECT 1"), status=INVALID)
    call(COMMIT, session, status=INVALID)
    call(ROLLBACK, session)
    handle = start_query(call, session, b"SELECT id FROM aila_postgres_state")
    assert call(NEXT, session, handle) == b""
    finish_query(call, session, handle)
    statement(call, session, b"DROP TABLE aila_postgres_state")


def check_streaming(call, session):
    query = b"SELECT CASE WHEN id = 3 THEN 10 / (id - 3) ELSE id END FROM generate_series(1, 4) AS id"
    handle = start_query(call, session, query)
    assert call(NEXT, session, handle) == values((INTEGER, 1))
    assert call(NEXT, session, handle) == values((INTEGER, 2))
    later_error = call(NEXT, session, handle, status=BIND_OR_TYPE)
    assert later_error == bytes([0]) + span(b"22012")
    finish_query(call, session, handle)

    handle = start_query(call, session, query)
    assert call(NEXT, session, handle) == values((INTEGER, 1))
    early_error = call(FINISH, session, handle, status=BIND_OR_TYPE)
    assert early_error == bytes([0]) + span(b"22012")
    call(RELEASE, session, handle)
    handle = start_query(call, session, b"SELECT id FROM generate_series(1, 64) AS id")
    assert call(NEXT, session, handle) == values((INTEGER, 1))
    finish_query(call, session, handle)


def check_types(call, session):
    handle = integer(call(PREPARE, session, payload=span(b"SELECT $1::SMALLINT")))
    call(QUERY, session, handle, bytes([1]) + values((INTEGER, 32768)), status=BIND_OR_TYPE)
    call(QUERY, session, handle, bytes([1]) + values((INTEGER, -32768)))
    assert call(NEXT, session, handle) == values((INTEGER, -32768))
    finish_query(call, session, handle)
    exact = start_query(call, session, b"SELECT 1.25::NUMERIC")
    call(NEXT, session, exact, status=BIND_OR_TYPE)
    finish_query(call, session, exact)
    call(PREPARE, session, payload=span(b"COPY (SELECT 1) TO STDOUT"), status=UNSUPPORTED)
    healthy = start_query(call, session, b"SELECT 3::BIGINT")
    assert call(NEXT, session, healthy) == values((INTEGER, 3))
    finish_query(call, session, healthy)


if __name__ == "__main__":
    adapter, host, port, database, user = sys.argv[1:]
    call = load_adapter(adapter)
    config = configure(os.fsencode(database), os.fsencode(host), int(port), os.fsencode(user),
                       connect_timeout=3000, query_timeout=10000)
    session = integer(call(OPEN, payload=config))
    check_transaction(call, session)
    check_streaming(call, session)
    check_types(call, session)
    call(CLOSE, session)
    print("PASS PostgreSQL SQLSTATE, rollback after failure, streaming and exact type checks")
