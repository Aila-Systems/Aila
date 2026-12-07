#!/usr/bin/env python3
"""Measure input and frame submission in an isolated Wayland session."""

import argparse
import hashlib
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
MESSAGE_TIMEOUT_SECONDS = 8
WARMUP = 4
APPLICATIONS = {
    "purchases": ((900, 572), "JOURNAL CLOSED"),
    "editor": ((754, 462), "FORM EDITOR CLOSED"),
    "report": ((400, 300), "REPORT WINDOW CLOSED"),
}
KEY_ACTIONS = {
    ("purchases", "tab"): (("journal", "ctrl+Tab", 15), ("report", "ctrl+Tab", 15)),
    ("purchases", "focus"): (("tab-bar", "F6", 64), ("content", "F6", 64)),
    ("purchases", "text"): (("insert", "1", 2), ("erase", "BackSpace", 14)),
    ("purchases", "selection"): (("highlight", "ctrl+a", 30), ("caret", "End", 107)),
    ("purchases", "report-zoom"): (("zoom-in", "equal", 13), ("zoom-out", "minus", 12)),
    ("editor", "focus"): (("required-button", "Tab", 15), ("caption", "shift+Tab", 15)),
    ("editor", "text"): (("insert", "x", 45), ("erase", "BackSpace", 14)),
    ("editor", "selection"): (("highlight", "ctrl+a", 30), ("caret", "End", 107)),
    ("report", "report-scroll-key"): (("down", "Down", 108), ("up", "Up", 103)),
}
SURFACE = r"wl_surface[#@](\d+)"
BUFFER = r"wl_buffer[#@](\d+)"
CALLBACK = r"wl_callback[#@](\d+)"
XDG_SURFACE = r"xdg_surface[#@](\d+)"
XDG_TOPLEVEL = r"xdg_toplevel[#@](\d+)"
SHELL_SURFACE = re.compile(r"\.get_xdg_surface\(new id " + XDG_SURFACE + r", " + SURFACE)
TOPLEVEL = re.compile(XDG_SURFACE + r"\.get_toplevel\(new id " + XDG_TOPLEVEL)
SHM_BUFFER = re.compile(r"wl_shm_pool[#@]\d+\.create_buffer\(new id " + BUFFER + r", \d+, (\d+), (\d+),")
DMABUF = re.compile(r"\.create_immed\(new id " + BUFFER + r", (\d+), (\d+),")
ATTACH = re.compile(SURFACE + r"\.attach\(" + BUFFER + r",")
FRAME = re.compile(SURFACE + r"\.frame\(new id " + CALLBACK)
COMMIT = re.compile(SURFACE + r"\.commit\(\)")
WHEEL = re.compile(r"wl_pointer[#@]\d+\.axis\(\d+, 0, (-?[\d.]+)\)")
BUTTON_RELEASE = re.compile(r"wl_pointer[#@]\d+\.button\(\d+, \d+, 272, 0\)")
FRAME_MEMORY = re.compile(r"^AILA_GUI_MEMORY (CPU|GPU) (\d+) (\d+) (\d+) (\d+) (\d+) (\d+) (\d+)$", re.M)


class Protocol:
    def __init__(self, source, logfile):
        self.events = Queue()
        self.reader = Thread(target=self.read, args=(source, logfile), daemon=True)
        self.reader.start()
        self.surface = None
        self.shell_surface = None
        self.toplevel = None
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
                raise RuntimeError("Application closed before the expected Wayland message")
            arrived, line = event
            if match := SHELL_SURFACE.search(line):
                self.shell_surface, self.surface = match.groups()
            if (match := TOPLEVEL.search(line)) and match[1] == self.shell_surface:
                self.toplevel = match[2]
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

    def frame(self, size, since=0, require_presentation=False):
        painted = since
        if require_presentation:
            marker = re.compile(rf"^AILA_GUI_PRESENT {size[0]} {size[1]}$")
            painted, _ = self.wait(marker, since=since)
        committed, callback = self.wait(frame_size=size, since=painted)
        return committed, self.acknowledged(callback, committed)

    def configured(self, size, since):
        if self.toplevel is None:
            raise RuntimeError("The application toplevel has not been created")
        pattern = re.compile(rf"xdg_toplevel[#@]{re.escape(self.toplevel)}\.configure\({size[0]}, {size[1]},")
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


def origin(size):
    return tuple((available - current) // 2 for available, current in zip(OUTPUT_SIZE, size))


def key_pressed(code):
    return re.compile(rf"wl_keyboard[#@]\d+\.key\(\d+, \d+, {code}, 1\)")


def place_pointer(size, x, y):
    left, top = origin(size)
    pointer("mousemove", left + x, top + y)


def click_frame(protocol, size, x, y):
    place_pointer(size, x, y)
    time.sleep(0.15)
    sent = time.monotonic_ns()
    pointer("click", "--delay", 0, 1)
    released, _ = protocol.wait(BUTTON_RELEASE, since=sent)
    protocol.frame(size, released)


def key_frame(protocol, size, key, code, *, require_presentation=False):
    sent = time.monotonic_ns()
    pointer("key", "--delay", 0, key)
    pressed, _ = protocol.wait(key_pressed(code), since=sent)
    committed, acknowledged = protocol.frame(size, pressed, require_presentation=require_presentation)
    return pressed, committed, acknowledged


def resize_frame(protocol, previous, size, scale, require_presentation=False, *, app="purchases"):
    if app != "report":
        place_pointer(previous, previous[0] - 54 * scale // 100, 16 * scale // 100)
    sent = time.monotonic_ns()
    if app == "report":
        pointer("key", "--delay", 0, "F11")
    else:
        pointer("click", "--delay", 0, 1)
    configured = protocol.configured(size, sent)
    committed, acknowledged = protocol.frame(size, configured, require_presentation=require_presentation)
    return configured, committed, acknowledged


def prepare_action(protocol, size, scale, app, action):
    if app == "purchases" and action in ("tab", "report-zoom", "report-resize"):
        click_frame(protocol, size, 40 * scale // 100, 82 * scale // 100)
    if app == "editor" and action in ("focus", "text", "selection"):
        click_frame(protocol, size, size[0] * 69 // 100, 162 * scale // 100)
    if app == "purchases" and action in ("focus", "text", "selection"):
        key_frame(protocol, size, "ctrl+f", 33)
        if action == "selection":
            key_frame(protocol, size, "1", 2)
    if action == "wheel":
        place_pointer(size, 400 * scale // 100, 200 * scale // 100)
    if action == "report-scroll":
        place_pointer(size, size[0] // 2, size[1] // 2)


def frame_pixels(size):
    # Allow composition before reading the outer X11 image. Reads never
    # contribute to the measured intervals.
    time.sleep(0.13)
    left, top = origin(size)
    environment = os.environ | {"DISPLAY": os.environ["AILA_OUTER_DISPLAY"]}
    image = subprocess.check_output(["import", "-window", "root", "-crop",
                                     f"{size[0]}x{size[1]}+{left}+{top}", "-depth", "8", "rgba:-"],
                                    env=environment, timeout=6)
    if len(image) != size[0] * size[1] * 4:
        raise RuntimeError("Compositor readback has the wrong dimensions")
    return hashlib.sha256(image).hexdigest()


def interaction_cases(protocol, normal_size, size, scale, app, action, samples, verify_pixels, memory_pid):
    measurements = {}
    reference_pixels = {}
    axis_units = {}
    memory_before = process_memory(memory_pid) if memory_pid is not None else None
    memory = {}
    # For actions with two states, collect the same number in each state.
    count = samples if action == "wheel" else samples * 2
    for index in range(count + WARMUP):
        axis = None
        if action in ("resize", "report-resize"):
            label, next_size = ("maximize", OUTPUT_SIZE) if size == normal_size else ("restore", normal_size)
            dispatched, committed, acknowledged = resize_frame(
                protocol, size, next_size, scale, require_presentation=True, app=app)
            size = next_size
        elif action in ("wheel", "report-scroll"):
            label, button = ("scroll", 5) if action == "wheel" else (("down", 5), ("up", 4))[index % 2]
            sent = time.monotonic_ns()
            pointer("click", "--delay", 0, button)
            dispatched, axis = protocol.wait(WHEEL, since=sent)
            committed, acknowledged = protocol.frame(size, dispatched, require_presentation=action == "report-scroll")
        else:
            label, key, code = KEY_ACTIONS[app, action][index % 2]
            dispatched, committed, acknowledged = key_frame(
                protocol, size, key, code, require_presentation=action == "report-scroll-key")
        if memory_pid is not None:
            memory.setdefault(label, []).append(process_memory(memory_pid))
        if verify_pixels and (index in (WARMUP - 2, WARMUP - 1) or index >= count + WARMUP - 2):
            pixels = frame_pixels(size)
            if action == "wheel":
                reference_pixels[index] = pixels
            elif index < WARMUP:
                reference_pixels[label] = pixels
            elif reference_pixels[label] != pixels:
                raise RuntimeError(f"Pixels in state {label!r} changed after repeating {action!r}")
        if index >= WARMUP:
            commits, callbacks, measured_size = measurements.setdefault(label, ([], [], size))
            if measured_size != size:
                raise RuntimeError(f"Window size changed unexpectedly during {label!r}")
            commits.append((committed - dispatched) / 1e6)
            if acknowledged is not None:
                callbacks.append((acknowledged - dispatched) / 1e6)
            if axis is not None:
                axis_units.setdefault(label, []).append(float(axis[1]))
    if verify_pixels and len(set(reference_pixels.values())) < 2:
        raise RuntimeError(f"The frame did not visibly change during {action!r}")
    cases = []
    for label, (commits, callbacks, measured_size) in measurements.items():
        case = {"application": app, "action": action, "state": label,
                "scale_percent": scale, "width": measured_size[0], "height": measured_size[1],
                "samples": len(commits), "dispatch_to_commit_ms": quantiles(commits),
                "dispatch_to_callback_ms": quantiles(callbacks),
                "commit_samples_ms": commits, "callback_samples_ms": callbacks}
        if action in ("resize", "report-resize"):
            case["dispatch_event"] = "xdg_toplevel.configure"
            case["verified_application_present"] = True
        if verify_pixels:
            case["pixels"] = "changed" if action == "wheel" else "repeated states match"
            if action != "wheel":
                case["pixels_sha256"] = reference_pixels[label]
        if label in axis_units:
            case["wayland_axis_units"] = axis_units[label]
        if memory_before is not None:
            case["memory_before_actions"] = memory_before
            case["process_memory"] = memory[label]
        cases.append(case)
    return cases


def process_memory(pid):
    fields = {"Rss": "rss_kib", "Pss": "pss_kib", "Anonymous": "anonymous_kib",
              "Private_Dirty": "private_dirty_kib", "VmHWM": "vm_hwm_kib"}
    memory = {}
    for path in ("smaps_rollup", "status"):
        for line in Path(f"/proc/{pid}/{path}").read_text().splitlines():
            name, _, value = line.partition(":")
            if name in fields:
                memory[fields[name]] = int(value.split()[0])
    if set(memory) != set(fields.values()):
        raise RuntimeError("Could not read all process memory counters")
    return memory


def run_soak(protocol, pid, normal_size, scale, cycles, verify_pixels):
    prepare_action(protocol, normal_size, scale, "purchases", "tab")
    key_frame(protocol, normal_size, "ctrl+Tab", 15)
    expected = frame_pixels(normal_size) if verify_pixels else None
    rss = [{"cycle": 0, "restored": process_memory(pid)}]
    for cycle in range(1, cycles + 1):
        resize_frame(protocol, normal_size, OUTPUT_SIZE, scale, require_presentation=True)
        place_pointer(OUTPUT_SIZE, 400 * scale // 100, 200 * scale // 100)
        for button in (5, 4):
            sent = time.monotonic_ns()
            pointer("click", "--delay", 0, button)
            dispatched, _ = protocol.wait(WHEEL, since=sent)
            protocol.frame(OUTPUT_SIZE, dispatched, require_presentation=True)
        key_frame(protocol, OUTPUT_SIZE, "ctrl+Tab", 15)
        key_frame(protocol, OUTPUT_SIZE, "equal", 13)
        key_frame(protocol, OUTPUT_SIZE, "minus", 12)
        key_frame(protocol, OUTPUT_SIZE, "ctrl+Tab", 15)
        expanded = process_memory(pid)
        resize_frame(protocol, OUTPUT_SIZE, normal_size, scale, require_presentation=True)
        rss.append({"cycle": cycle, "maximized": expanded, "restored": process_memory(pid)})
    if expected is not None and frame_pixels(normal_size) != expected:
        raise RuntimeError("The journal did not return to its initial pixels after the memory run")
    return [{"application": "purchases", "action": "soak", "scale_percent": scale, "cycles": cycles,
             "initial_and_final_pixels_match": verify_pixels, "process_memory": rss}]


def report_frame_memory(trace):
    frames = []
    for renderer, width, height, packet, texture, upload, vertices, vertex_capacity in FRAME_MEMORY.findall(trace):
        frames.append({"renderer": renderer.lower(), "width": int(width), "height": int(height),
                       "staged_frame_capacity_bytes": int(packet), "texture_bytes": int(texture),
                       "texture_upload_bytes": int(upload), "vertex_bytes": int(vertices),
                       "host_vertex_capacity_bytes": int(vertex_capacity)})
    if not frames:
        raise RuntimeError("The memory run did not observe a frame allocation")
    return frames


def live(program, directory, scale, maximized, samples, app, action, verify_pixels, renderer, profile_memory):
    scale_option = "--window" if renderer == "software" else "--window-gpu"
    if scale == 150:
        scale_option += "-150"
    initial_size, closed_marker = APPLICATIONS[app]
    environment = os.environ | {"GDK_BACKEND": "wayland", "GDK_SCALE": "1", "GTK_USE_PORTAL": "0",
                                "WAYLAND_DEBUG": "client"}
    if action in ("resize", "report-resize", "report-scroll", "report-scroll-key", "soak") or renderer != "software":
        environment["AILA_GUI_TRACE_PRESENT"] = "1"
    if action == "soak":
        environment["AILA_GUI_TRACE_MEMORY"] = "1"
    if renderer == "gpu-unavailable":
        environment["GDK_GL"] = "disable"
    command = [program, scale_option]
    if app == "report":
        command.append("--long-report")
    if app == "editor":
        layout = directory / "layout"
        layout.mkdir()
        command.append(layout)
    with (directory / "app.log").open("w") as output, (directory / "protocol.log").open("w") as log:
        process = subprocess.Popen(command, env=environment, stdout=output,
                                   stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        protocol = Protocol(process.stderr, log)
        try:
            normal_size = tuple(dimension * scale // 100 for dimension in initial_size)
            size = normal_size
            protocol.frame(size)
            if maximized:
                resize_frame(protocol, size, OUTPUT_SIZE, scale, app=app)
                size = OUTPUT_SIZE
            if action == "soak":
                cases = run_soak(protocol, process.pid, normal_size, scale, samples, verify_pixels)
            else:
                prepare_action(protocol, size, scale, app, action)
                cases = interaction_cases(protocol, normal_size, size, scale, app, action, samples, verify_pixels,
                                          process.pid if profile_memory else None)
            pointer("key", "alt+F4")
            if process.wait(timeout=MESSAGE_TIMEOUT_SECONDS) != 0:
                raise RuntimeError("Application returned an error while closing")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            protocol.reader.join(timeout=3)
    if closed_marker not in (directory / "app.log").read_text():
        raise RuntimeError("Application did not acknowledge closing")
    if renderer != "software" or action == "soak":
        trace = (directory / "protocol.log").read_text()
        gpu_frames = trace.count("AILA_GUI_GPU_PRESENT ")
        cpu_frames = trace.count("AILA_GUI_CPU_PRESENT ")
        if renderer == "gpu" and (gpu_frames == 0 or cpu_frames != 0):
            raise RuntimeError(f"Expected direct GPU frames, got {gpu_frames} GPU and {cpu_frames} CPU frames")
        if renderer == "gpu-unavailable" and (gpu_frames != 0 or cpu_frames == 0):
            raise RuntimeError(f"Expected software fallback, got {gpu_frames} GPU and {cpu_frames} CPU frames")
        if renderer == "software" and (gpu_frames != 0 or cpu_frames == 0):
            raise RuntimeError(f"Expected software frames, got {gpu_frames} GPU and {cpu_frames} CPU frames")
        for case in cases:
            case["presentation_renderer"] = "software-fallback" if renderer == "gpu-unavailable" else renderer
            if action == "soak":
                case["frame_memory"] = report_frame_memory(trace)
    return cases


def isolated(program, directory, scale, maximized, args):
    directory.mkdir()
    config = directory / "config"
    config.mkdir()
    environment = os.environ | {
        "XDG_CONFIG_HOME": str(config), "XDG_CACHE_HOME": str(directory / "cache"),
        "XDG_DATA_HOME": str(directory / "data"), "XDG_STATE_HOME": str(directory / "state"),
        "LIBGL_ALWAYS_SOFTWARE": "1", "QT_QPA_PLATFORM": "xcb",
    }
    action = directory / "session"
    command = [sys.executable, Path(__file__).resolve(), program, "--session", str(directory),
               "--scale", str(scale), "--samples", str(args.samples), "--app", args.app, "--action", args.action,
               "--renderer", args.renderer]
    if maximized:
        command.append("--maximized")
    if args.verify_pixels:
        command.append("--verify-pixels")
    if args.profile_memory:
        command.append("--profile-memory")
    action.write_text("#!/bin/sh\nexec " + shlex.join(map(str, command)) + "\n")
    action.chmod(0o700)
    launcher = Path(__file__).with_name("xvfb-gui.sh").resolve()
    with (directory / "kwin.log").open("w") as log:
        result = subprocess.run([launcher, "-a", "-s", "-screen 0 3920x2240x24", "sh", "-c",
                                 'export AILA_OUTER_DISPLAY="$DISPLAY"; exec "$@"', "sh",
                                 "kwin_wayland", "--socket", "aila-wheel",
                                 "--width", str(OUTPUT_SIZE[0]), "--height", str(OUTPUT_SIZE[1]),
                                 "--no-lockscreen", "--no-kactivities",
                                 # Override the desktop's default virtual keyboard.
                                 "--inputmethod", "/usr/bin/true", "--exit-with-session", action],
                                env=environment, stdout=log, stderr=subprocess.STDOUT,
                                timeout=max(45, args.samples * 3))
    metrics = directory / "metrics.json"
    if result.returncode or not metrics.is_file():
        last_lines = "\n".join((directory / "kwin.log").read_text().splitlines()[-24:])
        protocol_tail = ""
        if (directory / "protocol.log").is_file():
            protocol_tail = "\n".join((directory / "protocol.log").read_text().splitlines()[-12:])
        raise RuntimeError(f"Wayland {args.action} measurement failed\n{last_lines}\n{protocol_tail}")
    return json.loads(metrics.read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("program", type=Path, help="Built gui-purchases, gui-form-editor or gui-report executable")
    parser.add_argument("--app", choices=APPLICATIONS, default="purchases")
    parser.add_argument("--action", choices=("wheel", "tab", "focus", "text", "selection", "resize",
                                             "report-zoom", "report-resize", "report-scroll", "report-scroll-key", "soak"),
                        default="wheel")
    parser.add_argument("--samples", type=int, default=16, help="Measured events per state, or cycles for soak")
    parser.add_argument("--scale", type=int, choices=(100, 150))
    parser.add_argument("--maximized", action="store_true", help="Measure only the 4K case")
    parser.add_argument("--verify-pixels", action="store_true", help="Verify compositor readback after repeated actions")
    parser.add_argument("--profile-memory", action="store_true", help="Sample process memory after each action")
    parser.add_argument("--renderer", choices=("software", "gpu", "gpu-unavailable"), default="software",
                        help="Require direct GPU frames or exercise software fallback in Purchases")
    parser.add_argument("--session", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    program = args.program.resolve(strict=True)
    sample_limit = 256 if args.action == "soak" else 64
    if not 1 <= args.samples <= sample_limit:
        parser.error(f"--samples must be between 1 and {sample_limit} for {args.action}")
    if args.renderer != "software" and args.app != "purchases":
        parser.error("--renderer requires Purchases")
    resizing = args.action in ("resize", "report-resize", "soak")
    if (args.app, args.action) not in KEY_ACTIONS and (args.app, args.action) not in (
            ("purchases", "wheel"), ("purchases", "resize"), ("purchases", "report-resize"), ("editor", "resize"),
            ("purchases", "soak"), ("report", "report-scroll"), ("report", "resize")):
        parser.error(f"{args.action} is unavailable for {args.app}")
    if resizing and args.maximized:
        parser.error(f"{args.action} measures both window sizes in one session")
    if args.session is not None:
        result = live(program, args.session, args.scale, args.maximized, args.samples, args.app, args.action,
                      args.verify_pixels, args.renderer, args.profile_memory)
        (args.session / "metrics.json").write_text(json.dumps(result) + "\n")
        return
    commands = ["xvfb-run", "kwin_wayland", "xdotool", "dbus-run-session"]
    if args.verify_pixels:
        commands.append("import")
    for command in commands:
        if shutil.which(command) is None:
            parser.error(f"{command} is required")
    window_modes = (False,) if resizing else (False, True)
    if args.maximized:
        window_modes = (True,)
    with tempfile.TemporaryDirectory(prefix="aila-gui-") as temporary:
        cases = []
        for scale in (args.scale,) if args.scale else (100, 150):
            for maximized in window_modes:
                directory = Path(temporary) / f"{scale}-{int(maximized)}"
                cases.extend(isolated(program, directory, scale, maximized, args))
    print(json.dumps({"backend": "KWin Wayland in Xvfb", "warmup_actions": WARMUP, "cases": cases}, indent=2))


if __name__ == "__main__":
    main()
