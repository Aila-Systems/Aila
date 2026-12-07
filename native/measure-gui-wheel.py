#!/usr/bin/env python3
"""Measure wheel dispatch and frame submission in an isolated Wayland session."""

import argparse
import json
import math
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
from threading import Thread
import time


OUTPUT_SIZE = (3840, 2160)
START_SIZE = (900, 572)
MESSAGE_TIMEOUT_SECONDS = 8
SURFACE = r"wl_surface[#@](\d+)"
BUFFER = r"wl_buffer[#@](\d+)"
CALLBACK = r"wl_callback[#@](\d+)"
TOPLEVEL = re.compile(r"\.get_xdg_surface\(new id xdg_surface[#@]\d+, " + SURFACE)
SHM_BUFFER = re.compile(r"wl_shm_pool[#@]\d+\.create_buffer\(new id " + BUFFER + r", \d+, (\d+), (\d+),")
DMABUF = re.compile(r"\.create_immed\(new id " + BUFFER + r", (\d+), (\d+),")
ATTACH = re.compile(SURFACE + r"\.attach\(" + BUFFER + r",")
FRAME = re.compile(SURFACE + r"\.frame\(new id " + CALLBACK)
COMMIT = re.compile(SURFACE + r"\.commit\(\)")
WHEEL = re.compile(r"wl_pointer[#@]\d+\.axis\(\d+, 0, (-?[\d.]+)\)")


class Protocol:
    def __init__(self, source, logfile):
        self.events = Queue()
        self.reader = Thread(target=self.read, args=(source, logfile), daemon=True)
        self.reader.start()
        self.surface = None
        self.sizes = {}
        self.attached = None
        self.callback = None

    def read(self, source, logfile):
        for line in source:
            self.events.put((time.monotonic_ns(), line))
            logfile.write(line)
        self.events.put(None)

    def wait(self, pattern=None, *, frame_size=None, since=0):
        deadline = time.monotonic() + MESSAGE_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            try:
                event = self.events.get(timeout=max(0, deadline - time.monotonic()))
            except Empty:
                break
            if event is None:
                raise RuntimeError("Purchases closed before the expected Wayland message")
            arrived, line = event
            if match := TOPLEVEL.search(line):
                self.surface = match[1]
            if match := SHM_BUFFER.search(line) or DMABUF.search(line):
                self.sizes[match[1]] = (int(match[2]), int(match[3]))
            if (match := ATTACH.search(line)) and match[1] == self.surface:
                self.attached = self.sizes.get(match[2])
            if (match := FRAME.search(line)) and match[1] == self.surface:
                self.callback = match[2]
            if (match := COMMIT.search(line)) and match[1] == self.surface:
                size, callback = self.attached, self.callback
                self.attached = None
                self.callback = None
                if size is not None and size == frame_size and arrived >= since:
                    return arrived, callback
            if pattern is not None and arrived >= since and (match := pattern.search(line)):
                return arrived, match
        expected = f"a {frame_size} buffer commit" if frame_size else pattern.pattern
        raise RuntimeError(f"Timed out waiting for {expected}")

    def acknowledged(self, callback, since):
        # A Wayland frame callback confirms a compositor frame cycle, not
        # physical scanout. Some redraws do not request their own callback.
        if callback is None:
            return None
        pattern = re.compile(rf"wl_callback[#@]{re.escape(callback)}\.done\(")
        return self.wait(pattern, since=since)[0]


def pointer(*args):
    environment = os.environ | {"DISPLAY": os.environ["AILA_OUTER_DISPLAY"]}
    subprocess.run(["xdotool", *map(str, args)], check=True, env=environment,
                   stdout=subprocess.DEVNULL, timeout=3)


def quantiles(samples):
    if not samples:
        return None
    ordered = sorted(samples)
    return {"p50": round(statistics.median(ordered), 2),
            "p95": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 2)}


def live(program, directory, scale, maximized, samples):
    scale_option = "--window" if scale == 100 else "--window-150"
    environment = os.environ | {"GDK_BACKEND": "wayland", "GDK_SCALE": "1", "GTK_USE_PORTAL": "0",
                                "WAYLAND_DEBUG": "client"}
    directory.mkdir(exist_ok=True)
    with (directory / "app.log").open("w") as output, (directory / "protocol.log").open("w") as log:
        process = subprocess.Popen([program, scale_option], env=environment, stdout=output,
                                   stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        protocol = Protocol(process.stderr, log)
        try:
            size = tuple(dimension * scale // 100 for dimension in START_SIZE)
            committed, callback = protocol.wait(frame_size=size)
            protocol.acknowledged(callback, committed)
            left = (OUTPUT_SIZE[0] - size[0]) // 2
            top = (OUTPUT_SIZE[1] - size[1]) // 2
            if maximized:
                pointer("mousemove", left + size[0] - 54 * scale // 100,
                        top + 16 * scale // 100, "click", 1)
                size = OUTPUT_SIZE
                committed, callback = protocol.wait(frame_size=size)
                protocol.acknowledged(callback, committed)
                left = 0
                top = 0
            pointer("mousemove", left + 400 * scale // 100, top + 200 * scale // 100)
            submit_ms = []
            callback_ms = []
            axis_units = []
            for index in range(samples + 4):
                sent = time.monotonic_ns()
                pointer("click", "--delay", 0, 5)
                dispatched, axis = protocol.wait(WHEEL, since=sent)
                committed, callback = protocol.wait(frame_size=size, since=dispatched)
                acknowledged = protocol.acknowledged(callback, committed)
                if index >= 4:
                    axis_units.append(float(axis[1]))
                    submit_ms.append((committed - dispatched) / 1e6)
                    if acknowledged is not None:
                        callback_ms.append((acknowledged - dispatched) / 1e6)
            pointer("key", "alt+F4")
            if process.wait(timeout=MESSAGE_TIMEOUT_SECONDS) != 0:
                raise RuntimeError("Purchases returned an error while closing")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            protocol.reader.join(timeout=3)
    if "JOURNAL CLOSED" not in (directory / "app.log").read_text():
        raise RuntimeError("Purchases did not acknowledge closing")
    return {"scale_percent": scale, "width": size[0], "height": size[1], "samples": samples,
            "wayland_axis_units": axis_units,
            "dispatch_to_commit_ms": quantiles(submit_ms),
            "dispatch_to_callback_ms": quantiles(callback_ms),
            "commit_samples_ms": submit_ms, "callback_samples_ms": callback_ms}


def isolated(program, directory, scale, maximized, samples):
    directory.mkdir()
    runtime = directory / "runtime"
    runtime.mkdir(mode=0o700)
    config = directory / "config"
    portals = config / "xdg-desktop-portal"
    portals.mkdir(parents=True)
    # No desktop integration is needed for wheel input. Skip host portal
    # backends even if a component probes the private session bus.
    for name in ("portals.conf", "kde-portals.conf"):
        (portals / name).write_text("[preferred]\ndefault=none\n")
    environment = os.environ.copy()
    for key in ("WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
        environment.pop(key, None)
    environment.update(XDG_RUNTIME_DIR=str(runtime), XDG_CONFIG_HOME=str(config),
                       XDG_CACHE_HOME=str(directory / "cache"), XDG_DATA_HOME=str(directory / "data"),
                       XDG_STATE_HOME=str(directory / "state"), LIBGL_ALWAYS_SOFTWARE="1", QT_QPA_PLATFORM="xcb")
    action = directory / "session"
    command = [sys.executable, Path(__file__).resolve(), program, "--session", str(directory),
               "--scale", str(scale), "--samples", str(samples)]
    if maximized:
        command.append("--maximized")
    action.write_text("#!/bin/sh\nexec " + shlex.join(map(str, command)) + "\n")
    action.chmod(0o700)
    with (directory / "kwin.log").open("w") as log:
        result = subprocess.run(["xvfb-run", "-a", "-s", "-screen 0 3920x2240x24", "sh", "-c",
                                 'export AILA_OUTER_DISPLAY="$DISPLAY"; exec "$@"', "sh",
                                 "dbus-run-session", "--", "kwin_wayland", "--socket", "aila-wheel",
                                 "--width", str(OUTPUT_SIZE[0]), "--height", str(OUTPUT_SIZE[1]),
                                 "--no-lockscreen", "--no-kactivities",
                                 # Override the desktop's default virtual keyboard.
                                 "--inputmethod", "/usr/bin/true", "--exit-with-session", action],
                                env=environment, stdout=log, stderr=subprocess.STDOUT,
                                timeout=max(30, samples * 2))
    metrics = directory / "wheel.json"
    if result.returncode or not metrics.is_file():
        last_lines = "\n".join((directory / "kwin.log").read_text().splitlines()[-24:])
        raise RuntimeError(f"Wayland wheel measurement failed\n{last_lines}")
    return json.loads(metrics.read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("program", type=Path, help="Built gui-purchases executable")
    parser.add_argument("--samples", type=int, default=16)
    parser.add_argument("--scale", type=int, choices=(100, 150))
    parser.add_argument("--maximized", action="store_true", help="Measure only the 4K case")
    parser.add_argument("--session", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    program = args.program.resolve(strict=True)
    if not 1 <= args.samples <= 64:
        parser.error("--samples must be between 1 and 64")
    if args.session is not None:
        result = live(program, args.session, args.scale, args.maximized, args.samples)
        (args.session / "wheel.json").write_text(json.dumps(result) + "\n")
        return
    for command in ("xvfb-run", "kwin_wayland", "xdotool", "dbus-run-session"):
        if shutil.which(command) is None:
            parser.error(f"{command} is required")
    with tempfile.TemporaryDirectory(prefix="aila-wheel-") as temporary:
        cases = []
        for scale in (args.scale,) if args.scale else (100, 150):
            for maximized in (True,) if args.maximized else (False, True):
                directory = Path(temporary) / f"{scale}-{int(maximized)}"
                cases.append(isolated(program, directory, scale, maximized, args.samples))
    print(json.dumps({"backend": "KWin Wayland in Xvfb", "warmup_actions": 4, "cases": cases}, indent=2))


if __name__ == "__main__":
    main()
