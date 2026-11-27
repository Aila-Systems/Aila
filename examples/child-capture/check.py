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


def task_children(pid):
    path = Path(f"/proc/{pid}/task/{pid}/children")
    return {int(value) for value in path.read_text().split()}


def status_children(pid):
    children = set()
    for process in Path("/proc").iterdir():
        if not process.name.isdecimal():
            continue
        try:
            status = (process / "status").read_bytes()
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue  # Process exited, or the mount limits visibility to our own processes.
        for line in status.splitlines():
            if line.startswith(b"PPid:"):
                if int(line.split()[1]) == pid:
                    children.add(int(process.name))
                break
    return children


def available_observers():
    observers = []
    reasons = []
    # Keep a child alive while proving that each view can see our own children.
    with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.buffer.read()"],
                          stdin=subprocess.PIPE) as control:
        try:
            for observe in (task_children, status_children):
                try:
                    if control.pid in observe(os.getpid()):
                        observers.append(observe)
                    else:
                        reasons.append(f"{observe.__name__} did not see child {control.pid}")
                except OSError as error:
                    reasons.append(f"{observe.__name__}: {error}")
        finally:
            control.stdin.close()
            control.wait(timeout=8)
    if not observers:
        print("SKIP child-capture (procfs child check unavailable: " + "; ".join(reasons) + ")", file=sys.stderr)
        raise SystemExit(77)
    print("child-capture procfs control: " + ", ".join(observe.__name__ for observe in observers))
    return observers


def check_no_children(pid, observers):
    failures = []
    for observe in observers:
        try:
            found = observe(pid)
        except OSError as error:
            failures.append(str(error))
            continue
        assert not found, (observe.__name__, pid, found)
    if len(failures) == len(observers):
        print("SKIP child-capture (procfs child check unavailable: " + "; ".join(failures) + ")", file=sys.stderr)
        raise SystemExit(77)


def descriptors_of(child):
    try:
        return {entry.name: os.readlink(entry) for entry in Path(f"/proc/{child.pid}/fd").iterdir()}
    except (FileNotFoundError, PermissionError) as error:
        if child.poll() is not None:
            raise
        print(f"SKIP child-capture (procfs descriptor check unavailable: {error})", file=sys.stderr)
        raise SystemExit(77)


observers = available_observers()
for scenario, prepare in [("descriptors", None), ("pipe-failure", limit_descriptors)]:
    with subprocess.Popen([program, scenario, fixture, missing], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, preexec_fn=prepare) as child:
        try:
            marker(child, b"before\n")
            original = descriptors_of(child)
            assert set(original) == {"0", "1", "2"}, original
            check_no_children(child.pid, observers)
            child.stdin.write(b"+")
            child.stdin.flush()
            marker(child, b"after\n")
            final = descriptors_of(child)
            assert final == original, (original, final)
            check_no_children(child.pid, observers)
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
