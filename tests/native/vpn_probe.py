"""Client fixtures for the native VPN status endpoint in disposable namespaces."""

import base64
import contextlib
import http.client
import json
import os
from pathlib import Path
import resource
import selectors
import signal
import socket
import struct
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


def controller_command(work, uid):
    return [
        "bwrap", "--unshare-pid", "--unshare-ipc", "--die-with-parent", "--cap-add", "CAP_NET_ADMIN",
        "--clearenv", "--bind", str(work), "/", "--chdir", "/",
        "/controller", "/runtime", "/private.bin", str(uid),
    ]


@contextlib.contextmanager
def controller(work, uid):
    with subprocess.Popen(controller_command(work, uid), stderr=subprocess.PIPE, umask=0o007) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stderr, selectors.EVENT_READ)
                assert selector.select(4), "AILang controller did not report readiness"
                ready = process.stderr.readline()
            assert ready == b"controller ready\n", ready
            yield
        finally:
            process.terminate()
            process.wait(4)


def native_control_client(work, mode):
    client = work / "client-root"
    result = command(
        "bwrap", "--unshare-pid", "--unshare-ipc", "--die-with-parent", "--cap-drop", "ALL",
        "--clearenv", "--ro-bind", str(client), "/", "--ro-bind", str(work / "runtime"), "/runtime",
        "--chdir", "/", "/controller-client", mode,
    )
    assert result == b"ipc ok\n", result


def control_request(work, operation, payload=b""):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(3)
        client.connect(str(work / "runtime" / "control.sock"))
        request_id = 17
        request = struct.pack("<HBBI", 8 + len(payload), 1, operation, request_id) + payload
        client.sendall(request)
        with client.makefile("rb") as stream:
            size, version, reply_operation, reply_id = struct.unpack("<HBBI", stream.read(8))
            assert (version, reply_operation, reply_id) == (1, operation, request_id)
            assert 12 <= size <= 4096
            response = stream.read(size - 8)
    assert len(response) == size - 8
    return struct.unpack_from("<i", response)[0], response[4:]


def check_controller_ipc(work, wg):
    (work / "runtime").mkdir(mode=0o770)
    (work / "client-root" / "runtime").mkdir(parents=True)
    (work / "controller-client").rename(work / "client-root" / "controller-client")
    raw = base64.b64decode(command(wg, "genkey").strip(), validate=True)
    key = work / "private.bin"
    write_key(key, raw)
    peer = base64.b64decode(key_pair(wg, work / "unused-peer.key"), validate=True)
    unsupported = struct.pack("<IB", 0x0a530001, 32)
    allowed = struct.pack("<IB", 0x0a530002, 32)

    key.chmod(0o644)
    insecure = subprocess.run(controller_command(work, 0), capture_output=True, timeout=3)
    assert insecure.returncode == 2 and b"mode 0600" in insecure.stderr, insecure.stderr
    key.chmod(0o600)

    with controller(work, 1234):
        native_control_client(work, "denied")
    with controller(work, 0):
        native_control_client(work, "no-capability")
        assert control_request(work, 2, peer + bytes([1]) + unsupported) == (-22, b"")
        assert control_request(work, 2, peer + bytes([1]) + allowed) == (0, b"")
        status, peers = control_request(work, 1)
        assert status == 0 and peers == struct.pack("<H", 1) + peer + bytes(24)
        duplicate = subprocess.run(controller_command(work, 0), capture_output=True, timeout=3)
        assert duplicate.returncode == 2 and b"cannot lock" in duplicate.stderr, duplicate.stderr

    with controller(work, 0):
        status, peers = control_request(work, 1)
        assert status == 0 and peers == struct.pack("<H", 1) + peer + bytes(24)
        assert control_request(work, 3, peer) == (0, b"")
        assert control_request(work, 1) == (0, bytes(2))
        command("ip", "link", "set", "ailang-wg", "alias", "foreign")
        assert control_request(work, 2, peer + bytes([1]) + allowed) == (-19, b"")
    assert not command(wg, "show", "ailang-wg", "peers").strip()
    print("Native Unix controller, private key mode, restart and capability isolation verified.")


def check_config(work, wg):
    (work / "runtime").mkdir(mode=0o770)
    state = work / "state"
    state.mkdir(mode=0o700)
    write_key(work / "private.bin", base64.b64decode(command(wg, "genkey").strip(), validate=True))
    peers = [key_pair(wg, work / f"test-peer-{index}.key") for index in (1, 2)]
    for index, key in enumerate(peers, start=1):
        write_key(work / f"peer{index}.bin", base64.b64decode(key, validate=True))

    def step(number):
        result = command(
            "bwrap", "--unshare-pid", "--unshare-ipc", "--die-with-parent", "--cap-drop", "ALL",
            "--clearenv", "--bind", str(work), "/", "--chdir", "/", "/configuration", str(number),
        )
        assert result == b"config ok\n", result

    step(1)
    desired = state / "desired.bin"
    assert desired.stat().st_mode & 0o777 == 0o600
    assert struct.unpack("<4sHHI", desired.read_bytes()[:12]) == (b"AVPN", 1, 2, 2)
    (state / "desired.next").write_bytes(b"incomplete temporary data")
    with controller(work, 0):
        step(2)
        assert not (state / "desired.next").exists()
        assert set(command(wg, "show", "ailang-wg", "peers").decode().split()) == set(peers)
        step(3)
        assert command(wg, "show", "ailang-wg", "peers").decode().strip() == peers[1]
        assert struct.unpack("<4sHHI", desired.read_bytes()[:12]) == (b"AVPN", 1, 1, 3)
        damaged = bytearray(desired.read_bytes())
        damaged[4] = 2
        desired.write_bytes(damaged)
        step(4)
        assert command(wg, "show", "ailang-wg", "peers").decode().strip() == peers[1]
    print("Durable desired state, overlap validation and reconciliation after restart verified.")


def check_audit(work):
    state = work / "state"
    state.mkdir(mode=0o700)
    journal = state / "journal.jsonl"
    archive = state / "journal.jsonl.1"
    argv = [
        "bwrap", "--unshare-pid", "--unshare-ipc", "--die-with-parent", "--cap-drop", "ALL",
        "--clearenv", "--bind", str(work), "/", "--chdir", "/", "/audit",
    ]
    assert command(*argv, "1") == b"audit ok\n"
    assert all(path.stat().st_size <= 512 and path.stat().st_mode & 0o777 == 0o600 for path in (journal, archive))
    records = [json.loads(line) for path in (archive, journal) for line in path.read_text().splitlines()]
    assert records[-1]["event"] == "handshake" and records[-1]["operation_id"] == 8
    assert all(0 < item["time_ms"] <= time.time_ns() // 1_000_000 for item in records)
    assert all(item["peer"] == "AQIDBAUGBwgJCgsMDQ4PEBESExQVFhcYGRobHB0eHyA=" for item in records)
    with journal.open("ab") as file:
        file.write(b'{"incomplete"')
    assert command(*argv, "2") == b"audit ok\n"
    assert json.loads(journal.read_text().splitlines()[-1])["event"] == "reconciled"

    previous = b"{}\n" * 333
    journal.write_bytes(previous)

    def file_limit():
        resource.setrlimit(resource.RLIMIT_FSIZE, (1024, 1024))
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)

    failed_write = subprocess.run([*argv, "3"], capture_output=True, check=True, preexec_fn=file_limit, timeout=8)
    assert failed_write.stdout == b"audit ok\n"
    assert journal.read_bytes() == previous
    print("Journal rotation, recovery of an incomplete append and partial-write rollback verified.")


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
        elif mode == "controller-ipc":
            check_controller_ipc(Path(directory), wireguard)
        elif mode == "config":
            check_config(Path(directory), wireguard)
        elif mode == "audit":
            check_audit(Path(directory))
        else:
            raise ValueError(mode)
    except subprocess.CalledProcessError as error:
        print(error.stderr.decode(errors="replace"), file=sys.stderr)
        raise
