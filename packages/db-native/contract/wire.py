"""Wire helpers for native adapter regression tests."""

import ctypes
import struct


OPEN, CLOSE, BEGIN, COMMIT, ROLLBACK, PREPARE, RELEASE, EXECUTE, QUERY, NEXT, FINISH = range(1, 12)
SUCCESS, CONNECT, AUTHENTICATION, TIMEOUT, CONSTRAINT, BIND_OR_TYPE, BUSY, UNSUPPORTED, CLOSED, INVALID, UNKNOWN, CAPACITY, DRIVER = range(13)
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


def configure(database, host=b"", port=0, user=b"", password=b"", certificate=b"", *,
              verified=False, connect_timeout=0, query_timeout=0):
    return struct.pack("<Bqqq", verified, port, connect_timeout, query_timeout) + b"".join(
        span(field) for field in (database, host, user, password, certificate)
    )


def statement(call, session, sql, *parameters, status=SUCCESS):
    handle = integer(call(PREPARE, session, payload=span(sql)))
    result = call(EXECUTE, session, handle, values(*parameters), status=status)
    call(RELEASE, session, handle)
    return result
