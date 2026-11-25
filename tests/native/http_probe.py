"""Check the native HTTP status endpoint in a disposable network namespace."""

import contextlib
import http.client
import json
from pathlib import Path
import selectors
import socket
import subprocess
import sys
import time


REQUEST = b"GET /status HTTP/1.1\r\nHost: probe\r\n\r\n"


def command(*args):
    return subprocess.run(args, capture_output=True, check=True, timeout=8).stdout


@contextlib.contextmanager
def serve_probe(work, address, device):
    with subprocess.Popen(
        [
            "bwrap", "--unshare-pid", "--unshare-ipc", "--die-with-parent",
            "--clearenv", "--bind", str(work), "/", "--chdir", "/",
            "/http-probe", address, "0", device, "/config", "/journal",
        ],
        stderr=subprocess.PIPE,
    ) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stderr, selectors.EVENT_READ)
                assert selector.select(4), "AILang endpoint did not report its port"
                ready = process.stderr.readline()
            assert ready.strip().isdigit(), ready
            yield int(ready)
        finally:
            process.terminate()
            process.wait(4)


def receive_status(connection):
    response = http.client.HTTPResponse(connection)
    response.begin()
    assert response.status == 200, response.status
    assert response.getheader("Content-Type") == "application/json"
    return json.loads(response.read())["tunnel"]


def request_status(port, requested_path="/status"):
    with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)) as client:
        client.request("GET", requested_path)
        response = client.getresponse()
        return response.status, response.read()


def journal_events(work):
    return [
        json.loads(record) for record in (work / "journal").read_text().splitlines()
    ]


def check_loopback(work):
    command("ip", "link", "set", "lo", "up")
    (work / "config").write_text("ready\n")
    with serve_probe(work, "127.0.0.1", "lo") as port:
        with socket.create_connection(("127.0.0.1", port), timeout=1.5) as slow:
            slow.sendall(b"GET /status HTTP/1.1\r\nHost")
            status, body = request_status(port)
            assert status == 200 and body == b'{"tunnel":"ready"}\n'
            slow.settimeout(0.1)
            try:
                unexpected = slow.recv(1)
            except TimeoutError:
                pass
            else:
                raise AssertionError(("expected an unfinished request", unexpected))
            slow.settimeout(1.5)
            slow.sendall(b": probe\r\n\r\n")
            assert receive_status(slow) == "ready"

        with socket.create_connection(("127.0.0.1", port), timeout=4) as idle:
            idle.sendall(REQUEST[:-1])
            started = time.monotonic()
            assert idle.recv(1) == b"", "incomplete request should expire"
            assert time.monotonic() - started >= 2
        assert request_status(port, "/missing") == (404, b"")
        (work / "config").write_text("x" * 33)
        assert request_status(port) == (503, b"")
        (work / "config").unlink()
        assert request_status(port) == (503, b"")
        (work / "config").write_text("up\n")
        assert request_status(port) == (200, b'{"tunnel":"up"}\n')

    original = journal_events(work)
    expected = {"event": "status_read", "result": "ok"}
    assert original == [expected, expected, expected]
    (work / "config").write_text("paused\n")
    with serve_probe(work, "127.0.0.1", "lo") as port:
        status, body = request_status(port)
        assert status == 200 and json.loads(body) == {"tunnel": "paused"}
    assert journal_events(work) == original + [expected]
    assert (work / "journal").read_bytes() == b'{"event":"status_read","result":"ok"}\n' * 4
    print("Native HTTP status, config errors and recovery, slow clients, request expiry and journal restart verified.")


if __name__ == "__main__":
    check_loopback(Path(sys.argv[1]))
