import http.client
import json
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager


def until(read, description, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = read()
        if result is not None:
            return result
        time.sleep(0.01)
    raise AssertionError(description)


@contextmanager
def server(program, database, trace):
    with trace.open("w") as log, subprocess.Popen(
        [program, database], stdout=subprocess.DEVNULL, stderr=log
    ) as process:

        def listen_port():
            events = trace.read_text()
            if process.poll() is not None:
                raise AssertionError(f"server exited {process.returncode}\n{events}")
            ready = re.search(r"^listening port=(\d+)\n", events, re.MULTILINE)
            return int(ready[1]) if ready else None

        try:
            port = until(listen_port, "no listener startup event")
            assert 1 <= port <= 65535
            yield port
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


class Client:
    def __init__(self, port, seen):
        self.port = port
        self.seen = seen
        self.requests = {}

    def receive(self, response, status, body):
        data = response.read()
        assert response.status == status, (status, response.status, data)
        assert response.getheader("Connection") == "close", response.headers
        assert response.getheader("Content-Type") == "application/json"
        assert int(response.getheader("Content-Length")) == len(data)
        if status == 405:
            assert response.getheader("Allow") == "GET, POST"
        assert json.loads(data) == body, data
        request_id = response.getheader("X-Request-ID")
        assert request_id is not None and re.fullmatch(r"[0-9]+-[0-9]+-[0-9]+", request_id)
        assert request_id not in self.seen, request_id
        self.seen.add(request_id)
        self.requests[request_id] = status

    def request(self, method, target, status, body, *, input=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            headers = {}
            payload = None
            if input is not None:
                payload = json.dumps(input, ensure_ascii=False).encode()
                headers["Content-Type"] = "application/json"
            connection.request(method, target, payload, headers)
            self.receive(connection.getresponse(), status, body)
        finally:
            connection.close()

    def raw(self, parts, status, *, body=None, pause=0):
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as stream:
            stream.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            for part in parts:
                stream.sendall(part)
                if pause:
                    time.sleep(pause)
            with http.client.HTTPResponse(stream) as response:
                response.begin()
                self.receive(response, status, {"status": status} if body is None else body)

    def check_trace(self, trace):
        def entries():
            text = trace.read_text()
            matches = re.findall(r"^request id=(\S+) status=(\d+) delivered=1\n", text, re.MULTILINE)
            if len(matches) < len(self.requests):
                return None
            return matches

        matches = until(entries, f"missing correlated request events in {trace}")
        assert len(matches) == len(self.requests), matches
        assert {request_id: int(status) for request_id, status in matches} == self.requests, matches


def rows(database):
    with sqlite3.connect(database) as connection:
        return connection.execute("SELECT id, name FROM objects ORDER BY id").fetchall()


def run(program):
    ids = set()
    with tempfile.TemporaryDirectory(prefix="ailang-sqlite-http-") as directory:
        work = Path(directory)
        database = work / "objects.sqlite3"
        before = work / "before.log"
        after = work / "after.log"
        expected = [(1, "O'Brien"), (2, 'Жанна "Б."')]

        with server(program, database, before) as port:
            client = Client(port, ids)
            input = json.dumps([
                {"id": 1, "name": "O'Brien"},
                {"name": 'Жанна "Б."', "id": 2},
            ], ensure_ascii=False).encode()
            split = input.index("Ж".encode()) + 1
            client.raw([
                b"POST /objects HTTP/1.1\r",
                b"\nHost: localhost\r\nContent-Type: Application/JSON; charset=utf-8\r\n",
                f"Content-Length: {len(input)}\r\n\r\n".encode() + input[:split],
                input[split:],
            ], 201, body={"created": 2}, pause=0.01)
            assert rows(database) == expected
            client.check_trace(before)

        with server(program, database, after) as port:
            client = Client(port, ids)
            client.request("GET", "/objects/1", 200, {"id": 1, "name": "O'Brien"})
            client.request("GET", "/objects/2", 200, {"id": 2, "name": 'Жанна "Б."'})
            client.request("POST", "/objects", 409, {"status": 409}, input=[
                {"id": 3, "name": "rolled back"},
                {"id": 1, "name": "conflicting"},
            ])
            client.request("GET", "/objects/3", 404, {"status": 404})
            client.request("POST", "/objects", 400, {"status": 400}, input=[
                {"id": 5, "name": "valid row before an invalid row"},
                {"id": 6, "name": None},
            ])
            client.raw([
                b"POST /objects HTTP/1.1\r",
                b"\nHost: localhost\r\nContent-Length: 0\r\n",
                b"Content-Length: 0\r\n\r",
                b"\n",
            ], 400, pause=0.01)
            client.raw([
                b"POST /objects HTTP/1.1\r\nHost: localhost\r\nContent-Length: 0\r\n"
                b"Transfer-Encoding: chunked\r\n\r\n",
            ], 400)
            client.raw([
                b"POST /objects HTTP/1.1\r\nHost: localhost\r\nContent-Length: 8193\r\n\r\n",
            ], 413)
            client.request("PUT", "/objects", 405, {"status": 405})
            client.raw([b"GET /objects/1 HTTP/1.1\r\nHost:"], 408)
            client.check_trace(after)
        assert rows(database) == expected


run(Path(sys.argv[1]).resolve())
print("PASS sqlite-http: parameterized POST, GET after restart, conflict rollback, request logs and HTTP bounds")
