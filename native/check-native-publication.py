"""Exercise Linux bundle publication and reader pinning with distinct toolchains."""

import os
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path
from time import monotonic, sleep


ROOT = Path(__file__).resolve().parent.parent
REAL_MV = shutil.which("mv")
PUBLISH = ROOT / "bootstrap/publish-native.sh"
CLI = ROOT / "native/aila"


def fixture(bundle, tag):
    (bundle / "stdlib/sub").mkdir(parents=True)
    (bundle / "stdlib/aila.toml").write_text(tag + "\n")
    (bundle / "stdlib/sub/back").symlink_to("..")
    for image in ("ailac", "aila-build", "aila-fmt"):
        path = bundle / image
        script = f"#!/bin/sh\nprintf '%s\\n' '{tag}'\n"
        if image == "aila-build":
            script += """
if [ -n "${TEST_BUILD_READY:-}" ]; then
    : > "$TEST_BUILD_READY"
    while [ ! -f "$TEST_BUILD_GO" ]; do sleep 0.01; done
fi
"$1"
cat "$(dirname -- "$1")/stdlib/aila.toml"
"""
        path.write_text(script)
        path.chmod(0o755)


def launch(root, scratch, tag, env=None):
    work = Path(tempfile.mkdtemp(prefix="install-", dir=scratch))
    candidate = work / "candidate"
    fixture(candidate, tag)
    return subprocess.Popen(
        ["sh", PUBLISH, root / "ailac", work, candidate],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        start_new_session=True,
    )


def check_done(process):
    output, error = process.communicate(timeout=20)
    assert process.returncode == 0 and not error, (output, error)


def wait_for(path, process):
    deadline = monotonic() + 10
    while not path.exists():
        if process.poll() is not None:
            raise AssertionError(process.communicate())
        assert monotonic() < deadline, path
        sleep(0.01)


def stop(process):
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
    return process.communicate(timeout=5)


def snapshot(root):
    current = (root / ".aila-current").resolve(strict=True)
    assert current.parent == root / ".aila-versions", current
    tag = (current / "stdlib/aila.toml").read_text().strip()
    for image in ("ailac", "aila-build", "aila-fmt"):
        assert f"'{tag}'" in (current / image).read_text(), (current, image)
    assert (current / "stdlib/sub/back").readlink() == Path("..")
    return current, tag


with tempfile.TemporaryDirectory(prefix="aila-atomic-publication-") as directory:
    scratch = Path(directory)
    root = scratch / "sdk"
    root.mkdir()
    check_done(launch(root, scratch, "first"))
    previous, tag = snapshot(root)
    assert tag == "first"

    bindir = scratch / "bin"
    bindir.mkdir()
    shim = bindir / "mv"
    shim.write_text(
        "#!/usr/bin/env python3\n"
        "import os, pathlib, signal, subprocess, sys\n"
        f"real = {REAL_MV!r}\n"
        "args = sys.argv[1:]\n"
        "if args[-1] != os.environ['TEST_POINTER']:\n"
        "    os.execv(real, [real, *args])\n"
        "if os.environ['TEST_PHASE'] == 'after':\n"
        "    subprocess.run([real, *args], check=True)\n"
        "pathlib.Path(os.environ['TEST_MARKER']).touch()\n"
        "signal.pause()\n"
    )
    shim.chmod(0o755)

    for phase, expected in (("before", "first"), ("after", "after")):
        marker = scratch / phase
        fault = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", TEST_PHASE=phase,
                     TEST_POINTER=str(root / ".aila-current"), TEST_MARKER=str(marker))
        installation = launch(root, scratch, phase, fault)
        try:
            wait_for(marker, installation)
            assert snapshot(root)[1] == expected
        finally:
            stop(installation)
        assert snapshot(root)[1] == expected

    children = [launch(root, scratch, tag) for tag in ("concurrent-a", "concurrent-b")]
    try:
        while any(child.poll() is None for child in children):
            assert snapshot(root)[1] in {"after", "concurrent-a", "concurrent-b"}
            sleep(0.01)
        for child in children:
            check_done(child)
    finally:
        for child in children:
            if child.poll() is None:
                stop(child)
    _, old = snapshot(root)
    assert old in {"concurrent-a", "concurrent-b"}
    assert (previous / "ailac").is_file()

    ready, go = scratch / "build-ready", scratch / "build-go"
    pin = dict(os.environ, AILAC=str(root / "ailac"), TEST_BUILD_READY=str(ready), TEST_BUILD_GO=str(go))
    pin["AILABUILD"] = str(root / "aila-build")
    build = subprocess.Popen([CLI, "build"], env=pin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, start_new_session=True)
    try:
        wait_for(ready, build)
        check_done(launch(root, scratch, "latest"))
        assert snapshot(root)[1] == "latest"
        go.touch()
        output, error = build.communicate(timeout=10)
        assert build.returncode == 0 and not error and output.splitlines() == [old] * 3, (output, error)
    finally:
        if build.poll() is None:
            stop(build)

    selected, _ = snapshot(root)
    check_done(launch(root, scratch, "latest"))
    assert snapshot(root)[0] == selected

    for label, path in (("ailac", root / "ailac"), ("aila-build", root / "aila-build"),
                        ("aila-fmt", root / "aila-fmt"), ("stdlib", root / "stdlib")):
        assert path.readlink() == Path(".aila-current") / label, path

    legacy = scratch / "legacy"
    fixture(legacy, "legacy")
    (legacy / "stdlib").rename(legacy / ".old-sdk")
    (legacy / "stdlib").symlink_to(".old-sdk")
    check_done(launch(legacy, scratch, "replacement"))
    assert snapshot(legacy)[1] == "replacement"
    assert any((path / "stdlib/aila.toml").read_text() == "legacy\n"
               for path in (legacy / ".aila-versions").iterdir())
    print("Publication preserves complete bundles before and after interruption, across concurrent installs and for pinned builds.")
