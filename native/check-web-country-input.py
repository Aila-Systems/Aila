#!/usr/bin/env python3
"""Check real GTK input and presented pixels for the Aila Countries example."""

import argparse
import ctypes as C
import hashlib
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time


SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[1]
TITLE = "^Aila · Страны$"
WIDTH, HEIGHT = 568, 352
STAGES = (
    ("pointer", (80, 194), b"EVENT click canceled\n"),
    ("keyboard", "Down", b"EVENT Down canceled\n"),
    ("reset", "F8", b"EVENT F8 canceled\n"),
    ("default", "Down", b"EVENT Down default\n"),
    ("reopened", "F9", b"READY\n"),
    ("reopened-keyboard", "Down", b"EVENT Down canceled\n"),
)


def wait_marker(process, path, offset, marker):
    deadline = time.monotonic() + 10
    with path.open("rb") as log:
        log.seek(offset)
        while time.monotonic() < deadline:
            position = log.tell()
            line = log.readline()
            if line == marker:
                return log.tell()
            if line.endswith(b"\n"):
                continue
            if process.poll() is not None:
                raise RuntimeError(f"Process exited with {process.returncode} before {marker!r}")
            log.seek(position)
            time.sleep(0.02)
    raise RuntimeError(f"Timed out waiting for {marker!r}")


def window_for(pid):
    windows = sp.check_output(
        ["xdotool", "search", "--onlyvisible", "--all", "--pid", str(pid), "--name", TITLE],
        timeout=5, text=True,
    ).splitlines()
    if len(windows) != 1:
        raise RuntimeError(f"Expected one Countries window for PID {pid}, found {windows}")
    return windows[0]


def send_input(window, action, scale):
    sp.run(["xdotool", "windowfocus", "--sync", window], check=True, timeout=5)
    if not isinstance(action, str):
        x, y = [str((value * scale + 99) // 100) for value in action]
        sp.run(["xdotool", "mousemove", "--window", window, x, y, "click", "1"], check=True, timeout=5)
        return
    # Use the first-level X11 keycode. xdotool key F9 can synthesize Alt with some XKB maps.
    x11 = C.CDLL("libX11.so.6")
    xtest = C.CDLL("libXtst.so.6")
    x11.XOpenDisplay.argtypes = [C.c_char_p]
    x11.XOpenDisplay.restype = C.c_void_p
    x11.XCloseDisplay.argtypes = [C.c_void_p]
    x11.XStringToKeysym.argtypes = [C.c_char_p]
    x11.XStringToKeysym.restype = C.c_ulong
    x11.XKeysymToKeycode.argtypes = [C.c_void_p, C.c_ulong]
    x11.XKeysymToKeycode.restype = C.c_ubyte
    x11.XSync.argtypes = [C.c_void_p, C.c_int]
    xtest.XTestFakeKeyEvent.argtypes = [C.c_void_p, C.c_uint, C.c_int, C.c_ulong]
    display = x11.XOpenDisplay(None)
    if not display:
        raise RuntimeError("Cannot open isolated X11 display")
    try:
        keycode = x11.XKeysymToKeycode(display, x11.XStringToKeysym(action.encode("ascii")))
        if not keycode or not xtest.XTestFakeKeyEvent(display, keycode, 1, 0):
            raise RuntimeError(f"Cannot press X11 key {action}")
        if not xtest.XTestFakeKeyEvent(display, keycode, 0, 0):
            raise RuntimeError(f"Cannot release X11 key {action}")
        x11.XSync(display, 0)
    finally:
        x11.XCloseDisplay(display)


def rgba(path):
    return sp.check_output(["magick", str(path), "-alpha", "on", "-depth", "8", "rgba:-"], timeout=5)


def compare_frame(window, stage, reference, output, scale):
    shown = output / f"{stage}.x11.png"
    sp.run(["import", "-window", window, str(shown)], check=True, timeout=5)
    dimensions = sp.check_output(
        ["magick", "identify", "-format", "%wx%h", str(shown)], timeout=5, text=True,
    )
    expected_size = f"{WIDTH * scale // 100}x{HEIGHT * scale // 100}"
    if dimensions != expected_size:
        raise RuntimeError(f"{stage}: window size {dimensions} differs from {expected_size}")
    pixels = rgba(shown)
    if pixels != rgba(reference):
        raise RuntimeError(f"{stage}: X11 RGBA8 differs from {reference}")
    digest = hashlib.sha256(pixels).hexdigest()
    print(f"{scale}% {stage} {dimensions} XID={window} sha256={digest}", flush=True)
    return digest


def check_window(command, output, scale):
    log = output / "stdout.log"
    with log.open("wb") as stdout, (output / "stderr.log").open("wb") as stderr:
        with sp.Popen(command, stdin=sp.DEVNULL, stdout=stdout, stderr=stderr) as process:
            try:
                offset = wait_marker(process, log, 0, b"READY\n")
                window = window_for(process.pid)
                window_ids = {window}
                headless = output / "headless"
                opening = compare_frame(window, "opening", headless / "opening.png", output, scale)
                fd_dir = Path(f"/proc/{process.pid}/fd")
                initial_fds = sum(1 for _ in fd_dir.iterdir())
                print(f"{scale}% opening fd_count={initial_fds}", flush=True)
                for name, action, marker in STAGES:
                    send_input(window, action, scale)
                    offset = wait_marker(process, log, offset, marker)
                    current = window_for(process.pid)
                    if (action == "F9" and current in window_ids) or (action != "F9" and current != window):
                        raise RuntimeError(f"{name}: unexpected X11 window identity {current}")
                    window = current
                    window_ids.add(window)
                    compare_frame(window, name, headless / f"{name}.png", output, scale)
                for repeat in range(1, 6):
                    send_input(window, "F9", scale)
                    offset = wait_marker(process, log, offset, b"READY\n")
                    window = window_for(process.pid)
                    if window in window_ids:
                        raise RuntimeError(f"F9 reused X11 window identity {window}")
                    window_ids.add(window)
                    digest = compare_frame(window, f"reopen-{repeat}", headless / "opening.png", output, scale)
                    count = sum(1 for _ in fd_dir.iterdir())
                    print(f"{scale}% reopen-{repeat} fd_count={count}", flush=True)
                    if digest != opening or count != initial_fds:
                        raise RuntimeError("Reopen changed the initial frame or descriptor count")
                send_input(window, "Escape", scale)
                if process.wait(timeout=5) != 0:
                    raise RuntimeError("Escape did not exit successfully")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()


def check_scale(program, output, scale):
    fixtures = ROOT / "examples/web-countries-headless/fixtures"
    command = [str(program), str(fixtures / "countries.html"), str(fixtures / "countries.css")]
    expected = output / "headless"
    expected.mkdir(parents=True)
    headless_environment = os.environ.copy()
    for key in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET"):
        headless_environment.pop(key, None)
    sp.run(command + ["--headless-input", str(expected), str(scale)], check=True, env=headless_environment, timeout=30)
    check_window(command + ["--verify-input", str(scale)], output, scale)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("program", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="Absolute directory under the common target")
    parser.add_argument("--inside-xvfb", type=int, choices=(100, 150), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.output.is_absolute():
        parser.error("--output must be absolute")
    args.output = args.output.resolve()
    if not args.output.is_relative_to((ROOT / "target").resolve()):
        parser.error("--output must be under the checkout's common target directory")
    program = args.program.resolve(strict=True)
    if args.inside_xvfb:
        check_scale(program, args.output, args.inside_xvfb)
        return 0
    args.output.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="countries-input-", dir=args.output))
    print(f"Evidence: {run}", flush=True)
    environment = dict(os.environ, GDK_BACKEND="x11", GDK_SCALE="1", GDK_DPI_SCALE="1")
    for scale in (100, 150):
        status = sp.run(
            [str(ROOT / "native/xvfb-gui.sh"), "-a", "-s", "-screen 0 1280x900x24",
             sys.executable, str(SCRIPT), str(program), "--output", str(run / str(scale)), "--inside-xvfb", str(scale)],
            env=environment, timeout=90,
        ).returncode
        if status:
            return status
    return 0


if __name__ == "__main__":
    sys.exit(main())
