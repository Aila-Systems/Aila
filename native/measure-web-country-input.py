#!/usr/bin/env python3
"""Measure the native Countries input and frame lifecycle in private Xvfb."""

import argparse
from collections import Counter, defaultdict
import csv
import ctypes as C
import json
from hashlib import sha256
from math import ceil, isfinite
import os
from pathlib import Path
import runpy
import statistics
import struct
import subprocess as sp
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
PRIVATE_RUN = "AILA_COUNTRIES_PRIVATE_XVFB"
CASES = ("normal-100", "normal-150", "4k-100", "4k-150")
FIELDS = ("input", "width", "height", "total_ms", "restyle_layout_ms", "scene_ms", "raster_ms", "present_ms",
          "rgba_bytes", "glyph_mask_capacity")
TIMERS = FIELDS[3:8]
# Linux runtime layout.aila places the arena metadata after the scalar slots,
# stdout and error output fields, ioScratch, and stack boundary.
RECORD_ARENA_OFFSET = 616
ARENA_FIELDS = struct.Struct("<3Q")


def native_arena_address(program):
    data = program.read_bytes()
    if len(data) < 64 or data[:7] != b"\x7fELF\x02\x01\x01" or struct.unpack_from("<HH", data, 16) != (2, 62):
        raise ValueError("Arena sampling requires an Aila Linux x86-64 executable")
    headers = struct.unpack_from("<Q", data, 32)[0]
    entry_size, count = struct.unpack_from("<HH", data, 54)
    if entry_size != 56 or headers + entry_size * count > len(data):
        raise ValueError("Invalid ELF program headers for arena sampling")
    states = []
    for index in range(count):
        kind, flags, _, address, _, files, memory, _ = struct.unpack_from("<II6Q", data, headers + index * entry_size)
        if kind == 1 and flags == 6 and memory - files >= RECORD_ARENA_OFFSET + ARENA_FIELDS.size:
            states.append(address + files)
    if len(states) != 1:
        raise ValueError("Could not identify the Aila writable runtime state")
    return states[0] + RECORD_ARENA_OFFSET


def command(*args):
    return sp.check_output(args, timeout=6, text=True)


class X11:
    def __init__(self):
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
        xtest.XTestFakeButtonEvent.argtypes = [C.c_void_p, C.c_uint, C.c_int, C.c_ulong]
        x11.XWarpPointer.argtypes = [C.c_void_p, C.c_ulong, C.c_ulong, C.c_int, C.c_int,
                                   C.c_uint, C.c_uint, C.c_int, C.c_int]
        self.x11, self.xtest = x11, xtest
        self.display = self.x11.XOpenDisplay(None)
        if not self.display:
            raise RuntimeError("Cannot open isolated X11 display")

    def close(self):
        self.x11.XCloseDisplay(self.display)

    def key(self, name):
        keycode = self.x11.XKeysymToKeycode(self.display, self.x11.XStringToKeysym(name.encode("ascii")))
        if not keycode:
            raise RuntimeError(f"X11 has no keycode for {name}")
        self.toggle(self.xtest.XTestFakeKeyEvent, keycode)

    def button(self, window, logical, scale, button):
        x, y = ((v * scale + 99) // 100 for v in logical)
        self.x11.XWarpPointer(self.display, 0, int(window), 0, 0, 0, 0, x, y)
        self.toggle(self.xtest.XTestFakeButtonEvent, button)

    def toggle(self, callback, code):
        if not callback(self.display, code, 1, 0) or not callback(self.display, code, 0, 0):
            raise RuntimeError(f"Cannot drive XTEST code {code}")
        self.x11.XSync(self.display, 0)


def profile(line):
    fields = line.split()[1:]
    if len(fields) != len(FIELDS):
        raise RuntimeError(f"Malformed PROFILE {line!r}")
    values = [fields[0], *map(int, fields[1:3]), *map(float, fields[3:8]), *map(int, fields[8:])]
    data = dict(zip(FIELDS, values))
    if data["width"] < 1 or data["height"] < 1:
        raise RuntimeError(f"Invalid surface dimensions {line!r}")
    if any(not isfinite(data[name]) or data[name] < 0 for name in TIMERS):
        raise RuntimeError(f"Invalid timings {line!r}")
    if data["rgba_bytes"] != 4 * data["width"] * data["height"] or data["glyph_mask_capacity"] < 0:
        raise RuntimeError(f"Invalid frame/glyph accounting {line!r}")
    return data


class Benchmark:
    def __init__(self, process, log, x11, output, scale, normal, window_for, arena_address=None):
        self.process, self.log, self.x11 = process, log, x11
        self.output, self.scale, self.size = output, scale, normal
        self.window_for = window_for
        self.arena_address = arena_address
        self.window = None
        self.windows = set()
        self.phase, self.cycle = "startup", 0
        self.profile_rows, self.memory_rows, self.events = [], [], []
        self.noop = Counter()

    def wait(self, marker, name, action=None, allow_noop=False):
        deadline = time.monotonic() + 15
        found = []
        while time.monotonic() < deadline:
            position = self.log.tell()
            raw = self.log.readline()
            if not raw.endswith(b"\n"):
                if self.process.poll() is not None:
                    raise RuntimeError(f"Application exited {self.process.returncode} before {marker}")
                self.log.seek(position)
                time.sleep(0.002)
                continue
            line = raw.decode("utf-8").rstrip("\r\n")
            if line.startswith("PROFILE "):
                found.append(profile(line))
            if line == marker:
                break
            if line in ("READY", "RESIZED") or line.startswith("EVENT "):
                raise RuntimeError(f"Expected {marker!r}, received {line!r} in {self.phase}/{self.cycle}")
        else:
            raise RuntimeError(f"Timed out at {self.phase}/{self.cycle} waiting for {marker}")
        action = action or name
        change = bool(found)
        self.events.append(dict(phase=self.phase, cycle=self.cycle, action=action, marker=marker,
                                width=self.size[0], height=self.size[1], changed=change))
        if allow_noop and not change:
            self.noop[(self.phase, action)] += 1
            return False
        if len(found) != 1:
            raise RuntimeError(f"{marker} must match one PROFILE, received {found}")
        data = found[0]
        if data["input"] != name or (data["width"], data["height"]) != self.size:
            raise RuntimeError(f"Unexpected PROFILE {data} for {name} at {self.size}")
        self.profile_rows.append({"phase": self.phase, "cycle": self.cycle, "action": action, **data})
        return True

    def locate(self):
        current = self.window_for(self.process.pid)
        if current in self.windows:
            raise RuntimeError(f"Expected a new Countries XID, found {current}")
        self.window = current
        self.windows.add(self.window)
        command("xdotool", "windowfocus", "--sync", self.window)
        self.verify_geometry()

    def verify_geometry(self):
        geometry = dict(line.split("=", 1) for line in command("xdotool", "getwindowgeometry", "--shell",
                                                               self.window).splitlines() if "=" in line)
        actual = (int(geometry["WIDTH"]), int(geometry["HEIGHT"]))
        if actual != self.size:
            raise RuntimeError(f"Physical client size {actual} differs from {self.size}")

    def resize(self, size, action):
        if self.size == size:
            return
        command("xdotool", "windowsize", "--sync", self.window, *map(str, size))
        self.size = size
        self.wait("RESIZED", "resize", action)
        self.verify_geometry()

    def reopen(self, normal, target):
        self.x11.key("F9")
        self.size = normal
        self.wait("READY", "ready", "reopen")
        self.locate()
        self.sample("reopened")
        self.resize(target, "reopen-resize")

    def event_cycle(self, focus):
        if focus in ("mixed", "keyboard"):
            for key in ("Up", "Down"):
                self.x11.key(key)
                self.wait(f"EVENT {key} canceled", key, f"key-{key.lower()}")
        if focus in ("mixed", "pointer"):
            clicked = False
            for y in (184, 227):
                self.x11.button(self.window, (80, y), self.scale, 1)
                clicked |= self.wait("EVENT click canceled", "click", allow_noop=True)
            if not clicked:
                raise RuntimeError("Cycle contains no click mutation")
        if focus in ("mixed", "wheel"):
            scrolled = False
            for button, direction in ((5, "down"), (4, "up")):
                self.x11.button(self.window, (80, 194), self.scale, button)
                scrolled |= self.wait("EVENT wheel default", "wheel", f"wheel-{direction}", allow_noop=True)
            if not scrolled:
                raise RuntimeError("Cycle contains no scroll change")

    def proc(self, filename):
        return Path(f"/proc/{self.process.pid}") / filename

    def sample(self, stage):
        memory = {}
        for source, keys in (("status", ("VmRSS", "VmHWM", "Threads")),
                             ("smaps_rollup", ("Rss", "Anonymous"))):
            for line in self.proc(source).read_text().splitlines():
                key, _, value = line.partition(":")
                if key in keys:
                    memory[key] = int(value.split()[0])
        memory["fds"] = sum(1 for _ in self.proc("fd").iterdir())
        if self.arena_address is not None:
            with self.proc("mem").open("rb", buffering=0) as address_space:
                raw = os.pread(address_space.fileno(), ARENA_FIELDS.size, self.arena_address)
            if len(raw) != ARENA_FIELDS.size:
                raise RuntimeError("Short read of the child record-arena metadata")
            base, used, capacity = ARENA_FIELDS.unpack(raw)
            if base == 0 or base % os.sysconf("SC_PAGE_SIZE") or used % 8 or not 0 < used <= capacity:
                raise RuntimeError("Invalid record-arena metadata at the sampled address")
            memory.update(arena_bytes=used, arena_capacity=capacity)
        width, height = self.size
        self.memory_rows.append({"phase": self.phase, "cycle": self.cycle, "stage": stage,
                                 "width": width, "height": height, "xid": self.window, **memory})

    def capture(self, stage):
        path = self.output / f"x11-{stage}.png"
        command("import", "-window", self.window, str(path))
        size = command("magick", "identify", "-format", "%wx%h", str(path))
        if size != f"{self.size[0]}x{self.size[1]}":
            raise RuntimeError(f"External screenshot witnessed wrong physical size {size}")

    def summarize(self, failure):
        self.write_csv("profiles.csv", self.profile_rows, ("phase", "cycle", "action", *FIELDS))
        self.write_csv("events.csv", self.events, ("phase", "cycle", "action", "marker", "width", "height", "changed"))
        self.write_csv("memory.csv", self.memory_rows,
                       ("phase", "cycle", "stage", "width", "height", "xid", "VmRSS", "VmHWM", "Threads",
                        "Rss", "Anonymous", "fds", "arena_bytes", "arena_capacity"))
        groups = defaultdict(list)
        for row in self.profile_rows:
            if row["phase"] == "measured":
                groups[(row["width"], row["height"], row["action"])].append(row)
        data = []
        for (width, height, action), rows in sorted(groups.items()):
            timing = {field: quantiles([row[field] for row in rows]) for field in TIMERS}
            data.append({"width": width, "height": height, "input": rows[0]["input"], "action": action,
                         "samples": len(rows), **timing,
                         "rgba_bytes": rows[0]["rgba_bytes"],
                         "glyph_mask_capacity_max": max(row["glyph_mask_capacity"] for row in rows)})
        (self.output / "summary.json").write_text(json.dumps({
            "status": "FAIL" if failure else "PASS", "error": failure, "display": os.environ.get("DISPLAY"),
            "timings": data,
            "noop": [{"phase": p, "action": n, "samples": count} for (p, n), count in sorted(self.noop.items())],
            "events": self.events, "memory": self.memory_rows,
        }, indent=2) + "\n")
        for stat in data:
            print(f"{self.output.name} {stat['width']}x{stat['height']} {stat['action']} n={stat['samples']} "
                  f"p50={stat['total_ms']['p50']:g} ms p95={stat['total_ms']['p95']:g} ms", flush=True)

    def write_csv(self, name, rows, columns):
        with (self.output / name).open("w", newline="") as result:
            writer = csv.DictWriter(result, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)


def quantiles(values):
    return {"p50": statistics.median(values), "p95": sorted(values)[ceil(len(values) * 0.95) - 1]}


def scheduled(cycle, every):
    return every > 0 and cycle % every == 0


def run_case(args):
    case = args.inside_xvfb
    scale = int(case.split("-")[1])
    checker = runpy.run_path(str(args.root / "native/check-web-country-input.py"))
    normal = (checker["WIDTH"] * scale // 100, checker["HEIGHT"] * scale // 100)
    physical_4k = case.startswith("4k")
    target = (3840, 2160) if physical_4k else normal
    alternate = (3648, 2052) if physical_4k else (normal[0] + 120, normal[1] + 60)
    output = args.output / case
    output.mkdir()
    arena_address = native_arena_address(args.program) if args.arena else None
    x11 = X11()
    try:
        log_path = output / "stdout.log"
        with log_path.open("wb") as stdout, (output / "stderr.log").open("wb") as stderr:
            mode = "--benchmark-input-gpu" if args.gpu else "--benchmark-input"
            command = [args.program, args.html, args.css, mode, str(scale)]
            with sp.Popen(command, stdout=stdout, stderr=stderr, stdin=sp.DEVNULL) as process, log_path.open("rb") as log:
                runner = Benchmark(process, log, x11, output, scale, normal, checker["window_for"], arena_address)
                failure = None
                try:
                    runner.wait("READY", "ready", "open")
                    runner.locate()
                    runner.sample("initial-ready")
                    runner.resize(target, "initial-resize")
                    runner.phase = "warmup"
                    for cycle in range(1, args.warmup + 1):
                        runner.cycle = cycle
                        runner.event_cycle(args.focus)
                    runner.sample("after-warmup")
                    if args.smaps:
                        (output / "warm.smaps").write_text(runner.proc("smaps").read_text())
                    if args.capture:
                        runner.capture("after-warmup")
                    runner.phase = "measured"
                    for cycle in range(1, args.cycles + 1):
                        runner.cycle = cycle
                        runner.event_cycle(args.focus)
                        if scheduled(cycle, args.resize_every):
                            runner.resize(alternate, "resize-alternate")
                            runner.sample("alternate-size")
                            runner.resize(target, "resize-target")
                        if scheduled(cycle, args.reopen_every):
                            runner.reopen(normal, target)
                        runner.sample("cycle-end")
                    if args.smaps:
                        (output / "final.smaps").write_text(runner.proc("smaps").read_text())
                    if args.capture:
                        runner.capture("final")
                    runner.x11.key("Escape")
                    if process.wait(timeout=10):
                        raise RuntimeError(f"Unexpected exit {process.returncode} after Escape")
                except BaseException as error:
                    failure = str(error) or type(error).__name__
                    raise
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait()
                    runner.summarize(failure)
    finally:
        x11.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("program", type=Path)
    parser.add_argument("--root", type=Path, default=ROOT, help="Checkout containing the Xvfb helper and default fixtures")
    parser.add_argument("--output", type=Path, required=True, help="Absolute evidence directory under the common target")
    parser.add_argument("--html", type=Path)
    parser.add_argument("--css", type=Path)
    parser.add_argument("--case", action="append", choices=CASES, help="Repeat to select specific cases. Default: all four")
    parser.add_argument("--cycles", type=int, default=8, help="Measured cycles in each selected case")
    parser.add_argument("--focus", choices=("mixed", "keyboard", "pointer", "wheel"), default="mixed")
    parser.add_argument("--warmup", type=int, default=3, help="Warmup cycles, excluded from latency percentiles")
    parser.add_argument("--resize-every", type=int, default=4, help="Cycles between paired resizes, or zero to disable")
    parser.add_argument("--reopen-every", type=int, default=4, help="Cycles between F9 reopens, or zero to disable")
    parser.add_argument("--capture", action="store_true", help="Capture X11 frames after warmup and at the end")
    parser.add_argument("--smaps", action="store_true", help="Save process memory mappings after warmup and before Escape")
    parser.add_argument("--arena", action="store_true", help="Record the Aila Linux x86-64 record-arena cursor")
    parser.add_argument("--gpu", action="store_true", help="Request tracked GPU presentation and allow CPU recovery")
    parser.add_argument("--inside-xvfb", choices=CASES, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.cycles < 1 or min(args.warmup, args.resize_every, args.reopen_every) < 0:
        parser.error("Measured cycles must be positive and other counts must be nonnegative")
    if not args.output.is_absolute():
        parser.error("--output must be an absolute path")
    args.root = args.root.resolve(strict=True)
    args.output = args.output.resolve()
    if not args.output.is_relative_to((args.root / "target").resolve()):
        parser.error("--output must be under the checkout's common target directory")
    fixtures = args.root / "examples/web-countries-headless/fixtures"
    args.html = (args.html or fixtures / "countries.html").resolve(strict=True)
    args.css = (args.css or fixtures / "countries.css").resolve(strict=True)
    args.program = args.program.resolve(strict=True)
    if args.inside_xvfb:
        if os.environ.get(PRIVATE_RUN) != "1" or not os.environ.get("DISPLAY"):
            parser.error("Run through the private Xvfb launcher")
        run_case(args)
        return 0
    args.output.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="countries-benchmark-", dir=args.output))
    cases = tuple(dict.fromkeys(args.case or CASES))
    (run / "inputs.json").write_text(json.dumps({
        "cases": cases, "focus": args.focus, "cycles": args.cycles, "warmup": args.warmup,
        "resize_every": args.resize_every, "reopen_every": args.reopen_every, "arena": args.arena, "gpu_requested": args.gpu,
        "inputs": {name: {"path": str(path), "sha256": sha256(path.read_bytes()).hexdigest()}
                   for name, path in (("program", args.program), ("html", args.html), ("css", args.css))},
    }, indent=2) + "\n")
    print(f"Evidence: {run}", flush=True)
    statuses = {}
    env = dict(os.environ, GDK_BACKEND="x11", GDK_SCALE="1", GDK_DPI_SCALE="1")
    env[PRIVATE_RUN] = "1"
    flags = [name for name, enabled in (("--capture", args.capture), ("--smaps", args.smaps), ("--arena", args.arena),
                                        ("--gpu", args.gpu)) if enabled]
    try:
        display_help = command("xvfb-run", "--help")
    except FileNotFoundError:
        display_help = ""
    display_flag = "-d" if "--auto-display" in display_help else "-a"
    for case in cases:
        result = sp.run([args.root / "native/xvfb-gui.sh", display_flag, "-s", "-screen 0 4096x2304x24",
                         sys.executable, Path(__file__).resolve(), args.program, "--root", args.root,
                         "--output", run, "--html", args.html, "--css", args.css, "--cycles", str(args.cycles),
                         "--warmup", str(args.warmup), "--resize-every", str(args.resize_every),
                         "--reopen-every", str(args.reopen_every), "--focus", args.focus,
                         "--inside-xvfb", case, *flags], env=env)
        statuses[case] = result.returncode
        (run / "statuses.json").write_text(json.dumps(statuses, indent=2) + "\n")
    return max(map(abs, statuses.values()), default=0)


if __name__ == "__main__":
    sys.exit(main())
