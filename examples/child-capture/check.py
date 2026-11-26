from pathlib import Path
import os
import resource
import select
import signal
import subprocess
import sys


program, fixture, directory = sys.argv[1:]
missing = str(Path(fixture).with_name("nonexistent-child"))
cases = [
    ("streams", fixture, b"stdout 1048576 stderr 1048576 exit 7\n"),
    ("exits-127", fixture, b"exit 127\n"),
    ("absent", missing, b"launch ENOENT\n"),
    ("timeout", fixture, b"timeout\n"),
    ("timeout-after-eof", fixture, b"timeout\n"),
    ("sink-limit", fixture, b"partial stdout 8211\n"),
    ("environment", directory, b"working directory and explicit environment ok\n"),
]
for scenario, argument, expected in cases:
    environment = dict(os.environ, AILANG_MISSING="present in the wrapper")
    result = subprocess.run([program, scenario, argument], capture_output=True, timeout=15, env=environment)
    assert result.returncode == 0, (scenario, result)
    assert result.stdout == expected and not result.stderr, (scenario, result)


def marker(child, expected):
    assert select.select([child.stderr], [], [], 15)[0], (expected, child.poll())
    assert child.stderr.readline() == expected, (expected, child.poll())


def limit_descriptors():
    resource.setrlimit(resource.RLIMIT_NOFILE, (6, 6))


for scenario, prepare in [("descriptors", None), ("pipe-failure", limit_descriptors)]:
    with subprocess.Popen([program, scenario, fixture, missing], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, preexec_fn=prepare) as child:
        try:
            descriptors = Path(f"/proc/{child.pid}/fd")
            descendants = Path(f"/proc/{child.pid}/task/{child.pid}/children")
            marker(child, b"before\n")
            original = {entry.name: os.readlink(entry) for entry in descriptors.iterdir()}
            assert set(original) == {"0", "1", "2"}, original
            assert not descendants.read_text().strip()
            child.stdin.write(b"+")
            child.stdin.flush()
            marker(child, b"after\n")
            final = {entry.name: os.readlink(entry) for entry in descriptors.iterdir()}
            assert final == original, (original, final)
            assert not descendants.read_text().strip()
            child.stdin.write(b"+")
            child.stdin.flush()
            stdout, stderr = child.communicate(timeout=8)
            assert child.returncode == 0 and not stdout and not stderr, (child.returncode, stdout, stderr)
        finally:
            if child.poll() is None:
                child.kill()


def close_standard_streams():
    for descriptor in range(3):
        os.close(descriptor)


closed = subprocess.run([program, "closed-stdio", fixture], capture_output=True, timeout=15,
                        preexec_fn=close_standard_streams)
assert closed.returncode == 0 and not closed.stdout and not closed.stderr, closed


def discard_child_exit_status():
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)


discarded = subprocess.run([program, "discarded-child-status", fixture], capture_output=True, timeout=15,
                           preexec_fn=discard_child_exit_status)
assert discarded.returncode == 0 and not discarded.stdout and not discarded.stderr, discarded
