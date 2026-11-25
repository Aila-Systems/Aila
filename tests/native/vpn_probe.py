"""Client fixtures for the native VPN status endpoint in disposable namespaces."""

import base64
import contextlib
import http.client
import json
import os
from pathlib import Path
import selectors
import socket
import subprocess
import sys
import time


REQUEST = b"GET /status HTTP/1.1\r\nHost: probe\r\n\r\n"
TUNNEL = "10.83.0.1"
UNDERLAY_SERVER = "192.0.2.1"
UNDERLAY_CLIENT = "192.0.2.2"


def command(*args, data=None):
    return subprocess.run(args, input=data, capture_output=True, check=True, timeout=8).stdout


@contextlib.contextmanager
def service(work, address, device):
    with subprocess.Popen(
        [
            "bwrap", "--unshare-pid", "--unshare-ipc", "--die-with-parent",
            "--clearenv", "--bind", str(work), "/", "--chdir", "/",
            "/probe", address, "0", device, "/config", "/journal",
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
    with service(work, "127.0.0.1", "lo") as port:
        with socket.create_connection(("127.0.0.1", port), timeout=1.5) as slow:
            slow.sendall(b"GET /status HTTP/1.1\r\nHost")
            status, body = request_status(port)
            assert status == 200 and json.loads(body) == {"tunnel": "ready"}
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

    original = journal_events(work)
    expected = {"event": "status_read", "result": "ok"}
    assert original == [expected, expected]
    (work / "config").write_text("paused\n")
    with service(work, "127.0.0.1", "lo") as port:
        status, body = request_status(port)
        assert status == 200 and json.loads(body) == {"tunnel": "paused"}
    assert journal_events(work) == original + [expected]
    print("Native HTTP status, slow clients, request expiry and journal restart verified.")


@contextlib.contextmanager
def client_namespace():
    with subprocess.Popen(["unshare", "--net", "sleep", "infinity"]) as process:
        try:
            child = Path(f"/proc/{process.pid}/ns/net")
            parent = Path("/proc/self/ns/net").readlink()
            deadline = time.monotonic() + 3
            while child.readlink() == parent:
                assert time.monotonic() < deadline, "cannot enter client network namespace"
                time.sleep(0.01)
            yield process.pid
        finally:
            process.terminate()
            process.wait(4)


def write_key(path, value):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
        file.write(value)


def key_pair(wg, private_path):
    private = command(wg, "genkey")
    write_key(private_path, private)
    return command(wg, "pubkey", data=private).decode().strip()


def run_native_control(work, operation):
    result = command(
        "bwrap", "--unshare-pid", "--unshare-ipc", "--die-with-parent", "--cap-add", "CAP_NET_ADMIN",
        "--clearenv", "--bind", str(work), "/", "--chdir", "/", "/control", operation,
    )
    assert result == b"control ok\n", result


def check_wireguard(work, wg, native_control):
    (work / "config").write_text("ready\n")
    server_key = str(work / "server.key")
    client_key = str(work / "client.key")
    server_public = key_pair(wg, server_key)
    client_public = key_pair(wg, client_key)
    with client_namespace() as pid:
        client = ["nsenter", "--target", str(pid), "--net"]
        command("ip", "link", "add", "outer-s", "type", "veth", "peer", "name", "outer-c")
        command("ip", "link", "set", "outer-c", "netns", str(pid))
        command("ip", "address", "add", UNDERLAY_SERVER + "/30", "dev", "outer-s")
        command("ip", "link", "set", "outer-s", "up")
        command(*client, "ip", "address", "add", UNDERLAY_CLIENT + "/30", "dev", "outer-c")
        command(*client, "ip", "link", "set", "outer-c", "up")
        command("ip", "link", "set", "lo", "up")
        command(*client, "ip", "link", "set", "lo", "up")

        command(*client, "ip", "link", "add", "wg-probe", "type", "wireguard")
        if native_control:
            write_key(work / "private.bin", base64.b64decode(Path(server_key).read_bytes().strip(), validate=True))
            write_key(work / "peer.bin", base64.b64decode(client_public, validate=True))
            run_native_control(work, "provision")
            allowed = command(wg, "show", "wg-probe", "allowed-ips").split()
            assert allowed == [client_public.encode(), b"10.83.0.2/32"], allowed
        else:
            command("ip", "link", "add", "wg-probe", "type", "wireguard")
            command(wg, "set", "wg-probe", "private-key", server_key, "listen-port", "51820",
                    "peer", client_public, "allowed-ips", "10.83.0.2/32")
            command("ip", "address", "add", TUNNEL + "/30", "dev", "wg-probe")
            command("ip", "link", "set", "wg-probe", "up")
        command(*client, wg, "set", "wg-probe", "private-key", client_key,
                "peer", server_public, "allowed-ips", TUNNEL + "/32", "endpoint", UNDERLAY_SERVER + ":51820")
        command(*client, "ip", "address", "add", "10.83.0.2/30", "dev", "wg-probe")
        command(*client, "ip", "link", "set", "wg-probe", "up")

        with service(work, TUNNEL, "wg-probe") as port:
            curl = [
                *client, "curl", "--noproxy", "*", "--silent", "--fail",
                "--connect-timeout", "2", "--max-time", "3", f"http://{TUNNEL}:{port}/status",
            ]
            assert json.loads(command(*curl)) == {"tunnel": "ready"}
            handshake = command(wg, "show", "wg-probe", "latest-handshakes").split()
            assert len(handshake) == 2 and int(handshake[1]) > 0, "expected a real WireGuard handshake"

            if native_control:
                run_native_control(work, "stats")
                run_native_control(work, "remove")
                assert not command(wg, "show", "wg-probe", "peers").strip()
                removed = subprocess.run(curl, capture_output=True, timeout=5)
                assert removed.returncode in (7, 28) and not removed.stdout, removed.returncode

            command(*client, "ip", "route", "replace", TUNNEL + "/32", "via", UNDERLAY_SERVER, "dev", "outer-c")
            route = command(*client, "ip", "route", "get", TUNNEL)
            assert b"via 192.0.2.1 dev outer-c" in route, route
            denied = subprocess.run(curl, capture_output=True, timeout=5)
            assert denied.returncode in (7, 28) and not denied.stdout, denied.returncode
    assert journal_events(work) == [{"event": "status_read", "result": "ok"}]
    print("WireGuard handshake and HTTP over tunnel verified. HTTP via the underlay was denied.")
    if native_control:
        print("Native interface provisioning, route and peer changes, statistics and revocation verified.")


if __name__ == "__main__":
    try:
        mode, directory, wireguard = sys.argv[1:]
        if mode == "loopback":
            check_loopback(Path(directory))
        elif mode in ("wireguard", "native-control"):
            check_wireguard(Path(directory), wireguard, native_control=mode == "native-control")
        else:
            raise ValueError(mode)
    except subprocess.CalledProcessError as error:
        print(error.stderr.decode(errors="replace"), file=sys.stderr)
        raise
