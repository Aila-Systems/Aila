"""Drive the AILang monitor against a real TCP port in its own network namespace."""

from pathlib import Path
import socket
import subprocess
import sys
import time


def wait_for_failed_probes(process, trace):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and process.poll() is None:
        if trace.exists() and trace.read_bytes().count(b"fail\n") == 4:
            return
        time.sleep(0.01)
    raise AssertionError("monitor did not record four closed-port probes")


def main(directory):
    subprocess.run(["ip", "link", "set", "lo", "up"], check=True)
    monitor = directory / "ail-monitor"
    trace = directory / "probes.trace"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = str(listener.getsockname()[1])
        args = [monitor, "live", "127.0.0.1", port, trace, "500", "7"]
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            try:
                wait_for_failed_probes(process, trace)
                listener.listen(8)
                stdout, stderr = process.communicate(timeout=6)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=3)

    assert process.returncode == 0 and not stderr, (process.returncode, stderr)
    assert trace.read_bytes() == b"fail\n" * 4 + b"ok\n" * 3
    assert stdout == (
        b"event 3: IncidentOpened (open_incident)\n"
        b"event 6: IncidentClosed (close_incident)\n"
    ), stdout
    replay = subprocess.run([monitor, "replay", trace], capture_output=True, check=True, timeout=5)
    assert replay.stdout == stdout and not replay.stderr, replay

    legacy = directory / "legacy.trace"
    # The first byte of the Unicode space is at the end of a read block.
    prefix = b"#" + b"x" * 4093 + b"\n" + "\u2003".encode()
    legacy.write_bytes(prefix + b"fail\r\nfail # old comment\nfail\nfail\nok\nok\nok")
    link = directory / "legacy-link.trace"
    link.symlink_to(legacy.name)
    replay = subprocess.run([monitor, "replay", link], capture_output=True, check=True, timeout=5)
    assert replay.stdout == stdout and not replay.stderr, replay

    for data, problem in ((b"\xff", b"invalid UTF-8"), (b"bad", b"expected ok or fail"),
                          (b"a b c d e", b"too many words")):
        legacy.write_bytes(b"# first line\n\n" + data)
        bad = subprocess.run([monitor, "replay", link], capture_output=True, timeout=5)
        assert bad.returncode == 2 and not bad.stdout, bad
        assert bytes(link) + b":3: " + problem in bad.stderr, bad

    retry = subprocess.run(args, capture_output=True, timeout=5)
    assert retry.returncode == 2 and b"create trace failed, errno 17" in retry.stderr, retry
    assert trace.read_bytes() == b"fail\n" * 4 + b"ok\n" * 3
    print("Live TCP outage and recovery matched replay with one open and one close.")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
