#!/usr/bin/env python3
"""Private SQL servers for driver contract and transport checks."""

import os
import secrets
import shlex
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path


MYSQL_IMAGE = "docker.io/library/mysql@sha256:8ab06871f85315a16804c7d32308089e969b40760267cac32ba7f7c5e62de090"
DATABASE = "aila_contract"
USER = "aila_test"


@dataclass(frozen=True)
class Certificates:
    directory: Path
    untrusted: Path

    @property
    def ca(self):
        return self.directory / "ca.pem"


@dataclass(frozen=True)
class Endpoint:
    port: int
    password: Path
    certificates: Certificates
    local_socket: Path | None = None

    def arguments(self, *, host="localhost", port=None, certificate=None):
        return [
            host, str(self.port if port is None else port), DATABASE, USER, str(self.password),
            str(self.certificates.ca if certificate is None else certificate),
        ]


def _openssl(*args):
    subprocess.run(["openssl", *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def create_certificates(directory):
    tls = directory / "tls"
    tls.mkdir(mode=0o755)
    ca_key = directory / "ca.key"
    ca = tls / "ca.pem"
    cert_request = directory / "server.csr"
    extensions = directory / "extensions"
    extensions.write_text("subjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth\n")
    _openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=Aila-test-CA",
             "-keyout", ca_key, "-out", ca)
    _openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost",
             "-keyout", tls / "server-key.pem", "-out", cert_request)
    _openssl("x509", "-req", "-in", cert_request, "-CA", ca, "-CAkey", ca_key, "-CAcreateserial",
             "-days", "2", "-extfile", extensions, "-out", tls / "server-cert.pem")
    untrusted = directory / "untrusted.pem"
    _openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=Aila-untrusted-CA",
             "-keyout", directory / "untrusted.key", "-out", untrusted)
    return Certificates(tls, untrusted)


def private_text(path, value):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
        stream.write(value)


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def wait_for_tcp(port):
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return
        except OSError:
            time.sleep(0.25)
    raise TimeoutError("dedicated MySQL server did not start")


@contextmanager
def mysql(directory, certificates, *, tls=True):
    directory.mkdir()
    engine = os.environ.get("AILA_DB_CONTAINER_ENGINE", "podman")
    password = secrets.token_hex(18)
    password_path = directory / "client-password"
    private_text(password_path, password)
    env_file = directory / "container.env"
    private_text(env_file, f"MYSQL_ROOT_PASSWORD={secrets.token_hex(18)}\nMYSQL_DATABASE={DATABASE}\n"
                           f"MYSQL_USER={USER}\nMYSQL_PASSWORD={password}\n")
    port = free_port()
    socket_dir = directory / "socket"
    socket_dir.mkdir()
    socket_dir.chmod(0o777)
    options = [
        "--ssl-ca=/aila-tls/ca.pem", "--ssl-cert=/aila-tls/server-cert.pem",
        "--ssl-key=/aila-tls/server-key.pem", "--require-secure-transport=ON",
    ] if tls else ["--tls-version="]
    # The server process in the mounted test directory runs as its container user.
    # The parent directory of the certificates remains private on the host.
    for path in certificates.directory.glob("*.pem"):
        path.chmod(0o644)
    args = [
        engine, "run", "-d", "--network=host", "--security-opt", "label=disable",
        "--env-file", env_file, "-v", f"{certificates.directory}:/aila-tls:ro",
        "-v", f"{socket_dir}:/aila-socket:rw", MYSQL_IMAGE,
        "--bind-address=127.0.0.1", f"--port={port}", "--socket=/aila-socket/mysql.sock", "--mysqlx=OFF", *options,
    ]
    container = subprocess.check_output(args, text=True).strip()
    try:
        try:
            wait_for_tcp(port)
        except TimeoutError:
            subprocess.run([engine, "logs", "--tail", "25", container], check=False)
            raise
        yield Endpoint(port, password_path, certificates, socket_dir / "mysql.sock")
    finally:
        subprocess.run([engine, "rm", "-f", container], check=True, stdout=subprocess.DEVNULL)


@contextmanager
def postgres(directory, certificates, *, tls=True):
    directory.mkdir()
    base = os.environ.get("AILA_DB_POSTGRES_BIN")

    def tool(name):
        return name if base is None else str(Path(base) / name)

    data = directory / "data"
    password_path = directory / "client-password"
    private_text(password_path, secrets.token_hex(18))
    subprocess.run(
        [tool("initdb"), "-D", data, f"--username={USER}", "--no-locale", "--encoding=UTF8",
         "--auth-local=trust", "--auth-host=scram-sha-256", f"--pwfile={password_path}"],
        check=True, stdout=subprocess.DEVNULL,
    )
    port = free_port()
    options = ["-p", str(port), "-k", str(directory), "-c", "listen_addresses=127.0.0.1", "-c", "ssl=off"]
    if tls:
        key = certificates.directory / "server-key.pem"
        key.chmod(0o600)
        options = options[:-2] + [
            "-c", "ssl=on", "-c", f"ssl_cert_file={certificates.directory / 'server-cert.pem'}",
            "-c", f"ssl_key_file={key}",
        ]
    log = directory / "server.log"
    try:
        subprocess.run([tool("pg_ctl"), "-D", data, "-l", log, "-o", shlex.join(options), "-w", "start"],
                       check=True, stdout=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
        if log.exists():
            print(log.read_text(), file=sys.stderr)
        raise
    try:
        subprocess.run([tool("createdb"), "-h", directory, "-p", str(port), "-U", USER, DATABASE], check=True)
        yield Endpoint(port, password_path, certificates)
    finally:
        subprocess.run([tool("pg_ctl"), "-D", data, "-m", "fast", "-w", "stop"], check=True,
                       stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    engine, *command = sys.argv[1:]
    if engine not in ("mysql", "postgres") or not command:
        raise SystemExit("usage: stand.py <mysql|postgres> <command> [command arguments...]")
    stand = mysql if engine == "mysql" else postgres
    with tempfile.TemporaryDirectory(prefix=f"aila-{engine}-") as work:
        directory = Path(work)
        certificates = create_certificates(directory)
        with stand(directory / "instance", certificates) as endpoint:
            subprocess.run([*command, *endpoint.arguments()], check=True)
