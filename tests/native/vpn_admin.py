"""End-to-end fixture for the native controller, web process and two VPN clients."""

import base64
import contextlib
import http.client
import json
import os
from pathlib import Path
import resource
import selectors
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time

from vpn_probe import TUNNEL, client_namespace, command, controller, key_pair, service, write_key


@contextlib.contextmanager
def admin_server(work, secure=False, requested=0, max_file_size=None):
    root = work / "web-root"
    args = [
        "bwrap", "--unshare-pid", "--unshare-ipc", "--die-with-parent", "--cap-drop", "ALL",
        "--clearenv", "--bind", str(root), "/", "--ro-bind", str(work / "runtime"), "/runtime",
        "--chdir", "/", "/admin", "/runtime", "/state", "/admin.secret", "/assets",
        "/server.pub", "192.0.2.1:51820", str(requested),
    ]
    if secure:
        args.append("https")
    def limit_files():
        resource.setrlimit(resource.RLIMIT_FSIZE, (max_file_size, max_file_size))
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)

    with subprocess.Popen(args, stderr=subprocess.PIPE,
                          preexec_fn=limit_files if max_file_size is not None else None) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stderr, selectors.EVENT_READ)
                assert selector.select(7), "administration endpoint did not report its port"
                port = process.stderr.readline()
            assert port.strip().isdigit(), port
            yield int(port)
        finally:
            process.terminate()
            process.wait(4)


class Admin:
    def __init__(self, port, secret):
        self.port = port
        self.secret = secret
        self.cookie = ""
        self.csrf = ""

    def call(self, method, path, body=None, authentication=True, csrf=True):
        headers = {}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if authentication and self.cookie:
            headers["Cookie"] = self.cookie
        if csrf and self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)) as connection:
            connection.request(method, path, data, headers)
            response = connection.getresponse()
            return response.status, response.headers, response.read()

    def login(self):
        status, headers, data = self.call("POST", "/api/login", {"secret": self.secret})
        assert status == 200, status
        cookie = headers["Set-Cookie"]
        assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Max-Age=1800" in cookie
        self.cookie = cookie.split(";", 1)[0]
        self.csrf = json.loads(data)["csrf_token"]
        assert self.cookie.startswith("ailang_session=") and len(self.csrf) == 64

    def status(self):
        status, _, data = self.call("GET", "/api/status")
        assert status == 200, status
        return json.loads(data)

    def mutate(self, method, body, expected, **kwargs):
        status, _, data = self.call(method, "/api/peers", body, **kwargs)
        assert status == expected, (method, status, expected, data)
        return json.loads(data)


def raw_status(port, head, body=b""):
    with socket.create_connection(("127.0.0.1", port), timeout=4) as connection:
        connection.sendall(head + body)
        with http.client.HTTPResponse(connection) as response:
            response.begin()
            return response.status


def check_http(port):
    target = b"POST /api/login HTTP/1.1\r\nHost: local\r\n"
    assert raw_status(port, target + b"\r\n") == 411
    assert raw_status(port, target + b"Content-Length: 99999\r\n\r\n") == 413
    assert raw_status(port, target + b"Content-Length: 0\r\nContent-Length: 2\r\n\r\n") == 400
    assert raw_status(port, target + b"Content-Length: 0\r\nTransfer-Encoding: chunked\r\n\r\n") == 400
    assert raw_status(port, target + b"Host: another\r\nContent-Length: 0\r\n\r\n") == 400
    assert raw_status(port, target + b"X-Large: " + b"a" * 4050 + b"\r\n\r\n") == 431
    assert raw_status(port, target + b"Content-Length: 0\r\n\r\n", b"extra") == 400


def prepare_web(work, wg):
    (work / "runtime").mkdir(mode=0o770)
    root = work / "web-root"
    (root / "runtime").mkdir(parents=True)
    (root / "state").mkdir(mode=0o700)
    shutil.copy2(work / "admin", root / "admin")
    shutil.copytree("examples/vpn/web", root / "assets")
    key = command(wg, "genkey")
    write_key(work / "private.bin", base64.b64decode(key.strip(), validate=True))
    server_public = command(wg, "pubkey", data=key).decode().strip()
    (root / "server.pub").write_text(server_public + "\n")
    secret = secrets.token_hex(32)
    write_key(root / "admin.secret", secret.encode() + b"\n")
    (work / "config").write_text("ready\n")
    command("ip", "link", "set", "lo", "up")
    return server_public, secret, key.strip()


def prepare_peer(work, wg, server_public, pid, index):
    enter = ["nsenter", "--target", str(pid), "--net"]
    server_octet = 1 + (index - 1) * 4
    external = f"192.0.2.{server_octet}"
    client_external = f"192.0.2.{server_octet + 1}"
    gateway = f"underlay-{index}"
    link = f"peer-net-{index}"
    address = f"10.83.0.{index + 1}"
    key_path = work / f"peer-{index}.key"
    public_key = key_pair(wg, key_path)
    command("ip", "link", "add", gateway, "type", "veth", "peer", "name", link)
    command("ip", "link", "set", link, "netns", str(pid))
    command("ip", "address", "add", external + "/30", "dev", gateway)
    command("ip", "link", "set", gateway, "up")
    command(*enter, "ip", "address", "add", client_external + "/30", "dev", link)
    command(*enter, "ip", "link", "set", link, "up")
    command(*enter, "ip", "link", "add", "wg-peer", "type", "wireguard")
    command(*enter, wg, "set", "wg-peer", "private-key", str(key_path))
    command(*enter, wg, "set", "wg-peer", "peer", server_public, "allowed-ips", TUNNEL + "/32",
            "endpoint", external + ":51820")
    command(*enter, "ip", "address", "add", address + "/32", "dev", "wg-peer")
    command(*enter, "ip", "link", "set", "wg-peer", "up")
    command(*enter, "ip", "route", "add", TUNNEL + "/32", "dev", "wg-peer")
    return enter, {"public_key": public_key, "allowed_ips": [address + "/32"]}


def client_request(peer, address, port, allowed, path="/status"):
    curl = [
        *peer, "curl", "--noproxy", "*", "--fail", "--silent",
        "--connect-timeout", "2", "--max-time", "3", f"http://{address}:{port}{path}",
    ]
    if allowed:
        assert json.loads(command(*curl)) == {"tunnel": "ready"}
    else:
        result = subprocess.run(curl, capture_output=True, timeout=5)
        assert result.returncode in (7, 28) and not result.stdout, result.returncode


def wait_for_handshakes(web, expected):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        peers = web.status()["peers"]
        if len(peers) == expected and all(peer["latest_handshake"] > 0 and peer["rx_bytes"] > 0
                                          and peer["tx_bytes"] > 0 for peer in peers):
            return
        time.sleep(0.05)
    raise AssertionError("handshake and counters did not reach the web process")


def check_admin(work, wg):
    server_public, secret, private = prepare_web(work, wg)
    with client_namespace() as first_pid, client_namespace() as second_pid:
        first, alice = prepare_peer(work, wg, server_public, first_pid, 1)
        second, bob = prepare_peer(work, wg, server_public, second_pid, 2)
        with controller(work, 0), service(work, TUNNEL, "ailang-wg") as vpn_port, admin_server(work) as port:
            web = Admin(port, secret)
            check_http(port)
            assert web.call("GET", "/")[0] == 200
            assert web.call("GET", "/app.js")[0] == 200
            assert web.call("GET", "/app.css")[0] == 200
            assert web.call("GET", "/api/peers")[0] == 401
            assert web.call("GET", "/api/logs")[0] == 401
            web.mutate("POST", alice, 401)
            assert web.call("POST", "/api/login", {"secret": "0" * 64})[0] == 401
            web.login()
            assert web.call("GET", "/api/session")[0] == 200
            web.mutate("POST", alice, 403, csrf=False)
            web.mutate("POST", alice, 401, authentication=False)
            assert not web.status()["peers"]
            assert web.mutate("POST", alice, 201)["revision"] == 1
            client_request(first, TUNNEL, vpn_port, True)
            wait_for_handshakes(web, 1)
            web.mutate("POST", {**bob, "allowed_ips": alice["allowed_ips"]}, 409)
            assert web.mutate("POST", bob, 201)["revision"] == 2
            client_request(first, TUNNEL, vpn_port, True)
            client_request(second, TUNNEL, vpn_port, True)
            wait_for_handshakes(web, 2)
            rendered, _, template = web.call("POST", "/api/template", {"public_key": bob["public_key"]})
            assert rendered == 200 and b"PrivateKey = <CLIENT_PRIVATE_KEY>\n" in template
            assert server_public.encode() in template and b"Endpoint = 192.0.2.1:51820" in template
            bob = {**bob, "allowed_ips": [*bob["allowed_ips"], "10.83.0.4/32"]}
            assert web.mutate("PUT", bob, 200)["revision"] == 3

            assert web.mutate("DELETE", {"public_key": alice["public_key"]}, 200)["revision"] == 4
            client_request(first, TUNNEL, vpn_port, False)
            client_request(second, TUNNEL, vpn_port, True)
            client_request(second, TUNNEL, port, False, "/")
            client_request(first, "192.0.2.1", port, False, "/")
            assert web.call("POST", "/api/logout", {})[0] == 204
            assert web.call("GET", "/api/status")[0] == 401
            old_cookie = web.cookie.encode()
            csrf = web.csrf.encode()

        with controller(work, 0), service(work, TUNNEL, "ailang-wg") as vpn_port, admin_server(work) as port:
            web = Admin(port, secret)
            web.login()
            effective = web.status()
            assert effective["revision"] == 4 and not effective["pending"] and effective["effective_count"] == 1
            assert effective["peers"][0]["public_key"] == bob["public_key"]
            assert effective["peers"][0]["allowed_ips"] == bob["allowed_ips"]
            assert command(wg, "show", "ailang-wg", "peers").decode().strip() == bob["public_key"]
            client_request(first, TUNNEL, vpn_port, False)
            client_request(second, TUNNEL, vpn_port, True)
            code, _, logs = web.call("GET", "/api/logs")
            assert code == 200
            for value in (private, secret.encode(), old_cookie.split(b"=", 1)[1], csrf, b"GET /status"):
                assert value not in logs
            events = [json.loads(line) for line in logs.splitlines()]
            action = [(event["operation_id"], event["event"]) for event in events]
            for item in [(1, "peer_added"), (2, "peer_added"), (3, "peer_updated"), (4, "peer_revoked")]:
                assert item in action, item
            assert len([event for event in events if event["event"] == "start"]) == 2
            assert {item["peer"] for item in events if item["event"] == "handshake"} >= {
                alice["public_key"], bob["public_key"],
            }
    print("Native admin, two WireGuard clients, update, revocation and service restart verified.")


def check_admin_failure(work, wg):
    _, secret, _ = prepare_web(work, wg)
    alice = {"public_key": key_pair(wg, work / "failure-peer.key"), "allowed_ips": ["10.83.0.2/32"]}
    with admin_server(work) as port:
        web = Admin(port, secret)
        web.login()
        pending = web.mutate("POST", alice, 503)
        assert pending["revision"] == 1 and pending["pending"] and pending["apply_error"] < 0
        assert pending["effective_count"] == 0 and not pending["peers"][0]["applied"]
        desired = work / "web-root" / "state" / "desired.bin"
        assert desired.is_file()
        with controller(work, 0):
            deadline = time.monotonic() + 4
            while web.status()["pending"]:
                assert time.monotonic() < deadline
                time.sleep(0.05)
            assert web.status()["peers"][0]["applied"]

    with controller(work, 0), admin_server(work, max_file_size=512) as port:
        web = Admin(port, secret)
        web.login()
        for index in range(6):
            status, _, raw = web.call("PUT", "/api/peers", {
                **alice, "allowed_ips": [f"10.83.0.{3 + index}/32"],
            })
            if status == 503:
                operation = json.loads(raw)
                assert operation["audit_error"] == -27 and operation["apply_error"] == 0
                assert operation["peers"][0]["applied"]
                break
            assert status == 200, status
        else:
            raise AssertionError("expected the journal to hit its file limit")
    print("Admin reports saved-but-pending changes and an applied change with a journal failure.")


@contextlib.contextmanager
def https_proxy(work, nginx):
    directory = work / "https"
    directory.mkdir(mode=0o700)
    shutil.copy2("examples/vpn/https/nginx.conf", directory / "nginx.conf")
    command("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", "/CN=192.0.2.1", "-addext", "subjectAltName=IP:192.0.2.1",
            "-keyout", str(directory / "server.key"), "-out", str(directory / "server.crt"))
    args = [nginx, "-e", "stderr", "-p", str(directory) + "/", "-c", str(directory / "nginx.conf"),
            "-g", "daemon off; master_process off; user root;"]
    environment = {key: value for key, value in os.environ.items() if key != "NGINX"}
    with subprocess.Popen(args, stderr=subprocess.PIPE, env=environment) as process:
        try:
            deadline = time.monotonic() + 3
            while True:
                if process.poll() is not None:
                    raise AssertionError(process.stderr.read().decode(errors="replace"))
                try:
                    with socket.create_connection(("127.0.0.1", 8443), timeout=0.1):
                        break
                except ConnectionRefusedError:
                    assert time.monotonic() < deadline, "nginx did not open the TLS listener"
                    time.sleep(0.02)
            yield directory / "server.crt"
        finally:
            process.terminate()
            process.wait(4)


def check_https(work, wg):
    nginx = shutil.which(os.environ.get("VPN_NGINX", "nginx"))
    assert nginx, "set VPN_NGINX to the nginx executable"
    _, secret, _ = prepare_web(work, wg)
    with client_namespace() as pid:
        client = ["nsenter", "--target", str(pid), "--net"]
        command("ip", "link", "add", "https-s", "type", "veth", "peer", "name", "https-c")
        command("ip", "link", "set", "https-c", "netns", str(pid))
        command("ip", "address", "add", "192.0.2.1/30", "dev", "https-s")
        command("ip", "link", "set", "https-s", "up")
        command(*client, "ip", "address", "add", "192.0.2.2/30", "dev", "https-c")
        command(*client, "ip", "link", "set", "https-c", "up")
        with controller(work, 0), admin_server(work, secure=True, requested=8080), https_proxy(work, nginx) as certificate:
            client_request(client, "192.0.2.1", 8080, False, "/")
            base = [*client, "curl", "--noproxy", "*", "--silent", "--max-time", "4", "--cacert", str(certificate)]
            server = "https://192.0.2.1:8443"
            denied = command(*base, "-o", "/dev/null", "-w", "%{http_code}", server + "/api/status")
            assert denied == b"401", denied
            cookie = work / "https" / "cookie"
            login = command(*base, "--fail", "-D", "-", "--cookie-jar", str(cookie),
                            "-H", "Content-Type: application/json", "--data-binary", "@-",
                            server + "/api/login", data=json.dumps({"secret": secret}).encode())
            headers, _, body = login.partition(b"\r\n\r\n")
            assert b"200 OK" in headers and b"; Secure" in headers
            assert len(json.loads(body)["csrf_token"]) == 64
            status = command(*base, "--fail", "--cookie", str(cookie), server + "/api/status")
            assert json.loads(status)["revision"] == 0
    print("Optional remote HTTPS, trusted certificate, Secure session and loopback backend verified.")


if __name__ == "__main__":
    try:
        mode, directory, wireguard = sys.argv[1:]
        if mode == "admin":
            check_admin(Path(directory), wireguard)
        elif mode == "admin-failure":
            check_admin_failure(Path(directory), wireguard)
        elif mode == "https":
            check_https(Path(directory), wireguard)
    except subprocess.CalledProcessError as error:
        print(error.stderr.decode(errors="replace"), file=sys.stderr)
        raise
