from pathlib import Path
import os
import socket
import ssl
import subprocess
import sys
from threading import Event, Thread
import time


program = Path(sys.argv[1]).resolve()
work = Path(sys.argv[2]).resolve()
work.mkdir()


def openssl(*args):
    result = subprocess.run(
        ["openssl", *args], cwd=work, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr)


validity = ("-not_before", "20250101000000Z", "-not_after", "20250131000000Z")
verification = "1736899200"  # 2025-01-15T00:00:00Z


def certificate(name, subject, issuer=None):
    arguments = [
        "req", "-x509", "-newkey", "rsa:2048", "-noenc", "-batch", "-sha256",
        "-subj", f"/CN={subject}", "-keyout", f"{name}.key", "-out", f"{name}.pem", *validity,
    ]
    if issuer is None:
        arguments += [
            "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        ]
    else:
        arguments += [
            "-CA", f"{issuer}.pem", "-CAkey", f"{issuer}.key",
            "-addext", "basicConstraints=critical,CA:FALSE",
            "-addext", f"subjectAltName=DNS:{subject}",
            "-addext", "extendedKeyUsage=serverAuth",
        ]
    openssl(*arguments)
    return work / f"{name}.pem", work / f"{name}.key"


ca, _ = certificate("trust", "AILang Local Test CA")
certificate("other-trust", "AILang Untrusted CA")
good = certificate("valid", "download.test", "trust")
wrong = certificate("wrong", "wrong.test", "trust")
untrusted = certificate("untrusted", "download.test", "other-trust")
output = work / "received body"
environment = dict(os.environ, HTTPS_PROXY="http://127.0.0.1:1", https_proxy="http://127.0.0.1:1",
                   ALL_PROXY="http://127.0.0.1:1", NO_PROXY="", no_proxy="")


def run_case(name, credentials, tail, diagnostic=None, stalled=False, verify=verification, redirect=None):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(*credentials)
    sni = []
    context.set_servername_callback(lambda connection, hostname, ssl_context: sni.append(hostname))
    request = []
    prefix_sent = Event()
    stop = Event()
    errors = []
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(5)
        port = listener.getsockname()[1]
        connections = {"relative": 2, "cycle": 4}.get(redirect, 1)

        def serve_response(index):
            raw, _ = listener.accept()
            with raw:
                raw.settimeout(3)
                with context.wrap_socket(raw, server_side=True) as connection:
                    header = b""
                    while b"\r\n\r\n" not in header and len(header) <= 16384:
                        part = connection.recv(4096)
                        if not part:
                            return
                        header += part
                    request.append(header)
                    if (redirect == "relative" and index == 0) or redirect in ("downgrade", "cycle"):
                        if redirect == "relative":
                            location = b"/final?k=v"
                        elif redirect == "downgrade":
                            location = f"http://download.test:{port}/final".encode()
                        else:
                            location = b"/artifact?k=v"
                        connection.sendall(
                            b"HTTP/1.1 302 Found\r\nLocation: " + location
                            + b"\r\nX-AILang: redirect\r\nConnection: close\r\nContent-Length: 9\r\n\r\nredirect!",
                        )
                        return
                    connection.sendall(b"HTTP/1.1 200 OK\r\nX-AILang: fixture\r\nConnection: close\r\n\r\nab")
                    prefix_sent.set()
                    if stalled:
                        stop.wait(4)
                        return
                    time.sleep(0.035)
                    connection.sendall(tail)
                    connection.unwrap().close()

        def serve():
            try:
                for index in range(connections):
                    serve_response(index)
            except (ssl.SSLError, BrokenPipeError, ConnectionResetError):
                if diagnostic is None:
                    errors.append(sys.exc_info()[1])
            except BaseException as error:
                errors.append(error)

        server = Thread(target=serve)
        server.start()
        output.write_bytes(b"old")
        timeout = "250" if stalled else "3000"
        started = time.monotonic()
        arguments = [str(program), "download.test", str(port), "127.0.0.1", "/artifact?k=v", str(ca),
                     verify, timeout, "5", str(output)]
        if redirect == "relative":
            arguments.append("--headers")
        try:
            result = subprocess.run(
                arguments, capture_output=True, timeout=6, env=environment,
            )
        finally:
            stop.set()
            server.join(6)
        elapsed = time.monotonic() - started

    assert not server.is_alive(), name
    assert not errors, (name, errors)
    assert sni == ["download.test"] * connections, (name, sni, result.stderr)
    if redirect == "relative":
        assert result.stdout == b"HTTP/1.1 200 OK\r\nX-AILang: fixture\r\nConnection: close\r\n\r\n", result.stdout
        assert len(request) == 2 and request[1].startswith(b"GET /final?k=v HTTP/1.1\r\n"), request
    else:
        assert not result.stdout, (name, result.stdout)
    if diagnostic is None:
        assert result.returncode == 0, (name, result.stderr)
        assert output.read_bytes() == b"abcde", (name, output.read_bytes())
    else:
        assert result.returncode == 2, (name, result.returncode, result.stderr)
        assert diagnostic in result.stderr, (name, result.stderr)
        assert output.read_bytes() == b"old", (name, output.read_bytes())
    assert not list(work.glob(".ailang-tmp-*")), name
    if credentials == good and verify == verification:
        if redirect in (None, "relative"):
            assert prefix_sent.is_set(), name
        assert request and request[0].startswith(b"GET /artifact?k=v HTTP/1.1\r\n"), (name, request)
        assert f"\r\nHost: download.test:{port}\r\n".encode() in request[0], (name, request)
    if stalled:
        assert 0.18 <= elapsed < 2.0, (name, elapsed)


provider = subprocess.run([str(program), "--provider"], capture_output=True, timeout=5, check=True)
assert b"libcurl/" in provider.stdout and b"OpenSSL/3." in provider.stdout, provider.stdout
run_case("exact split close-delimited body", good, b"cde")
run_case("wrong hostname", wrong, b"cde", b"HTTPS certificate verification failed")
run_case("untrusted chain", untrusted, b"cde", b"HTTPS certificate verification failed")
run_case("verification date outside validity", good, b"cde", b"HTTPS certificate verification failed", verify="1893456000")
run_case("no Content-Length and one byte too many", good, b"cdef", b"HTTPS byte limit exceeded")
run_case("stalled stream", good, b"", b"HTTPS deadline exceeded", stalled=True)
run_case("relative HTTPS redirect and response headers", good, b"cde", redirect="relative")
run_case("HTTP downgrade blocked", good, b"", b"HTTPS redirect protocol rejected", redirect="downgrade")
run_case("redirect cycle limit", good, b"", b"HTTPS redirect limit exceeded", redirect="cycle")
print("PASS https-download: DNS override/SNI, explicit CA and clock, split body, bounded redirects and headers, failures roll back")
