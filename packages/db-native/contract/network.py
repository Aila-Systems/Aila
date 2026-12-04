#!/usr/bin/env python3
"""Verify driver behavior when a private TCP relay withholds the server reply."""

import selectors
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from stand import create_certificates, mysql, postgres


class Relay:
    def __init__(self, backend, *, drop_reply=False):
        self.backend = backend
        self.drop_reply = drop_reply
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.listener.settimeout(0.1)
        self.port = self.listener.getsockname()[1]
        self.halt = threading.Event()
        self.armed = threading.Event()
        self.forwarded = threading.Event()
        self.dropped = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self._serve)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.halt.set()
        self.thread.join(timeout=6)
        self.listener.close()
        if self.thread.is_alive():
            raise RuntimeError("relay did not exit")
        if self.error is not None:
            raise RuntimeError("relay failed") from self.error

    def _serve(self):
        try:
            while not self.halt.is_set():
                try:
                    downstream, _ = self.listener.accept()
                    break
                except TimeoutError:
                    continue
            else:
                return
            with downstream, socket.create_connection(("127.0.0.1", self.backend), timeout=3) as upstream:
                upstream.settimeout(3)
                downstream.settimeout(3)
                with selectors.DefaultSelector() as selector:
                    selector.register(downstream, selectors.EVENT_READ, upstream)
                    selector.register(upstream, selectors.EVENT_READ, downstream)
                    while not self.halt.is_set():
                        for key, _ in selector.select(timeout=0.05):
                            data = key.fileobj.recv(65536)
                            if not data:
                                return
                            if key.fileobj is upstream and self.drop_reply and self.forwarded.is_set():
                                self.dropped.set()
                                return
                            key.data.sendall(data)
                            if key.fileobj is downstream and self.armed.is_set():
                                self.forwarded.set()
        except OSError as error:
            if not self.halt.is_set():
                self.error = error


def command(program, driver, action, endpoint, **endpoint_overrides):
    return [program, driver, *endpoint.arguments(**endpoint_overrides), action]


def run_action(program, driver, action, endpoint, **endpoint_overrides):
    result = subprocess.run(command(program, driver, action, endpoint, **endpoint_overrides),
                            capture_output=True, timeout=12, text=True)
    if result.returncode != 0 or not result.stdout.endswith("PASS\n"):
        raise RuntimeError(f"{driver} {action} failed\n{result.stdout}{result.stderr}")
    return result.stdout


@contextmanager
def worker(program, driver, action, endpoint, relay):
    args = command(program, driver, action, endpoint, port=relay.port)
    process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stderr, selectors.EVENT_READ)
            if not selector.select(timeout=12):
                raise TimeoutError(f"{driver} {action} did not reach the injection barrier")
        banner = process.stderr.readline()
        if banner != b"armed\n":
            _, stderr = process.communicate(timeout=6)
            diagnostic = (banner + stderr).decode(errors="replace")
            raise RuntimeError(f"{driver} {action} stopped before the barrier\n{diagnostic}")
        relay.armed.set()
        process.stdin.write(bytes([1]))
        process.stdin.flush()
        yield process
        stdout, stderr = process.communicate(timeout=12)
        if process.returncode != 0 or not stdout.endswith(b"PASS\n"):
            diagnostic = (stdout + stderr).decode(errors="replace")
            raise RuntimeError(f"{driver} {action} failed after injection\n{diagnostic}")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=6)


def check_tls(program, driver, endpoint):
    run_action(program, driver, "ok", endpoint)
    run_action(program, driver, "reject", endpoint, host="127.0.0.1")
    run_action(program, driver, "reject", endpoint, certificate=endpoint.certificates.untrusted)
    print(f"PASS {driver} trusted TLS, wrong identity and untrusted CA", flush=True)


def check_timeout(program, driver, endpoint):
    # The kernel accepts the TCP connection, but this listener sends no handshake.
    limits = {"timeout": (0.6, 6), "short-timeout": (0.15, 0.95) if driver == "postgres" else (0.75, 6)}
    for action, (minimum, maximum) in limits.items():
        with socket.socket() as stalled:
            stalled.bind(("127.0.0.1", 0))
            stalled.listen(1)
            start = time.monotonic()
            run_action(program, driver, action, endpoint, port=stalled.getsockname()[1])
            elapsed = time.monotonic() - start
            if not minimum <= elapsed <= maximum:
                raise RuntimeError(f"{driver} {action} took {elapsed:.3f}s, expected {minimum}s to {maximum}s")
        print(f"PASS {driver} {action} at {elapsed:.3f}s", flush=True)
    run_action(program, driver, "query-timeout", endpoint)
    print(f"PASS {driver} query timeout capability", flush=True)


def check_query_loss(program, driver, endpoint):
    with Relay(endpoint.port) as relay, worker(program, driver, "query-drop", endpoint, relay):
        if not relay.forwarded.wait(timeout=5):
            raise TimeoutError(f"{driver} query never reached the server")
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if run_action(program, driver, "query-active", endpoint) == "active\nPASS\n":
                break
            time.sleep(0.1)
        else:
            raise TimeoutError(f"{driver} server did not show the active query")
        relay.halt.set()
    run_action(program, driver, "ok", endpoint)
    print(f"PASS {driver} disconnect during an observed active query", flush=True)


def check_commit_loss(program, driver, endpoint):
    run_action(program, driver, "setup", endpoint)
    with Relay(endpoint.port, drop_reply=True) as relay, worker(program, driver, "commit-drop", endpoint, relay):
        if not relay.dropped.wait(timeout=8):
            raise TimeoutError(f"{driver} server did not reply to the forwarded commit")
    run_action(program, driver, "count", endpoint)
    print(f"PASS {driver} commit unknown to the caller, marker committed once on the server", flush=True)


def main():
    driver, program = sys.argv[1:]
    stand = {"postgres": postgres, "mysql": mysql}[driver]
    with tempfile.TemporaryDirectory(prefix="aila-sql-net-") as work:
        directory = Path(work)
        certificates = create_certificates(directory)
        with stand(directory / "verified", certificates) as endpoint:
            check_tls(program, driver, endpoint)
            if endpoint.local_socket is not None:
                run_action(program, driver, "local", endpoint, host=str(endpoint.local_socket))
                print(f"PASS {driver} explicit Unix socket mode", flush=True)
            check_timeout(program, driver, endpoint)
            check_query_loss(program, driver, endpoint)
            check_commit_loss(program, driver, endpoint)
        with stand(directory / "plaintext", certificates, tls=False) as endpoint:
            run_action(program, driver, "reject", endpoint)
        print(f"PASS {driver} refuses plaintext fallback", flush=True)


if __name__ == "__main__":
    main()
