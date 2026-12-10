#!/usr/bin/env python3
from contextlib import contextmanager, closing
from importlib.util import module_from_spec, spec_from_file_location
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

from PIL import Image

from x11_surface import Display


ROOT = Path(__file__).resolve().parents[2]
OUTPUT_WIDTH = 3840
OUTPUT_HEIGHT = 2160
ROW_HEIGHT = 48


def command(*args, fail=True):
    return subprocess.run([str(value) for value in args], text=True, capture_output=True,
                          timeout=9, check=fail).stdout.strip()


def wait_for(predicate, label, timeout=15, interval=.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(interval)
    raise RuntimeError(f"Timeout waiting for {label}")


def wait_for_browser_viewport(page, geometry, state):
    width, height = geometry[2:]

    def matches():
        css_width, css_height, scale = page.evaluate("[innerWidth, innerHeight, devicePixelRatio]")
        return scale == 2 and abs(css_width * 2 - width) <= 1 and abs(css_height * 2 - height) <= 1

    wait_for(matches, f"Chromium {state} viewport at 2×")


def window(title):
    ids = command("xdotool", "search", "--onlyvisible", "--name", f"^{title}$", fail=False).splitlines()
    return int(ids[-1]) if ids else None


@contextmanager
def process(args, log, **kwargs):
    with log.open("wb") as stream:
        child = subprocess.Popen(args, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True, **kwargs)
        try:
            yield child
        finally:
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            else:
                try:
                    child.wait(7)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(4)


def proc_data(pid, tree=False, include_pss=False):
    processes = {}
    entries = Path("/proc").iterdir() if tree else (Path(f"/proc/{pid}"),)
    for path in entries:
        if not path.name.isdigit():
            continue
        try:
            stat = (path / "stat").read_text().rsplit(")", 1)[1].split()
            processes[int(path.name)] = (int(stat[1]), int(stat[11]) + int(stat[12]), int(stat[21]))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    found = {pid}
    descendants = {entry for entry, (parent, _, _) in processes.items() if parent in found}
    while descendants - found:
        found.update(descendants)
        descendants = {entry for entry, (parent, _, _) in processes.items() if parent in found}
    ticks = sum(processes[entry][1] for entry in found if entry in processes)
    rss = sum(processes[entry][2] for entry in found if entry in processes)
    result = {"cpu_s": ticks / os.sysconf("SC_CLK_TCK"), "rss_mib": rss * os.sysconf("SC_PAGE_SIZE") / 2**20}
    if include_pss:
        pss_kib = 0
        for entry in found:
            try:
                data = Path(f"/proc/{entry}/smaps_rollup").read_text()
                pss_kib += int(re.search(r"^Pss:\s+(\d+)", data, re.M)[1])
            except OSError:
                continue
        result["pss_mib"] = pss_kib / 1024
    return result


def glyphs(image):
    mask = image.convert("L").point(lambda value: 255 if value < 110 else 0)
    segments = []
    start = None
    for x in range(mask.width + 1):
        marked = x < mask.width and bool(mask.crop((x, 0, x + 1, mask.height)).getbbox())
        if marked and start is None:
            start = x
        elif not marked and start is not None:
            section = mask.crop((start, 0, x, mask.height))
            section = section.crop(section.getbbox())
            segments.append((section.size, section.tobytes()))
            start = None
    return segments


def glyph_top(image):
    return image.convert("L").point(lambda value: 255 if value < 110 else 0).getbbox()[1]


def glyph_shape(pattern):
    size, data = pattern
    return Image.frombytes("L", size, data).resize((20, 30), Image.Resampling.NEAREST).tobytes()


def recognize(pattern, alphabet, shapes):
    if pattern in alphabet:
        return alphabet[pattern]
    wanted = glyph_shape(pattern)
    ranked = sorted((sum(left != right for left, right in zip(wanted, candidate)) / 600, digit)
                    for digit, candidate in shapes.items())
    return ranked[0][1] if ranked[0][0] <= .21 and ranked[1][0] - ranked[0][0] >= .07 else "?"


class Bench:
    def __init__(self, output, reference=None):
        self.output = output
        self.reference = reference
        self.inner = Display(os.environ["DISPLAY"])
        self.outer = Display(os.environ["AILA_PARITY_OUTER_DISPLAY"])
        geometry = wait_for(lambda: next((geo for geo in map(self.outer.geometry, self.outer.children())
                                          if geo[2:] == (OUTPUT_WIDTH, OUTPUT_HEIGHT)), None), "nested KWin output")
        self.offset = geometry[:2]

    def coords(self, x, y, window_id=None):
        if window_id is not None:
            left, top, _, _ = self.inner.geometry(window_id)
            x += left
            y += top
        return x + self.offset[0], y + self.offset[1]

    def move(self, window_id, x, y):
        self.outer.pointer(*self.coords(x, y, window_id))

    def capture(self, window_id, name):
        left, top, width, height = self.inner.geometry(window_id)
        image = self.outer.image(*self.coords(left, top), width, height)
        image.save(self.output / f"{name}.png")
        return image

    def start_window(self, window_id):
        command("xdotool", "windowactivate", "--sync", window_id)
        command("xdotool", "windowsize", "--sync", window_id, 1360, 1480)
        command("xdotool", "windowmove", window_id, 64, 64)
        time.sleep(1)
        assert self.inner.geometry(window_id)[2:] == (1360, 1480), "initial client size"

    def idle(self, app, tree, logfile, page=None):
        frames = lambda: sum(1 for line in logfile.read_text().splitlines() if line.startswith("AILA_GUI_PRESENT "))

        def metric():
            return {item["name"]: item["value"] for item in page.call("Performance.getMetrics")["metrics"]}

        before_metric = metric() if page is not None else {}
        before_count = frames()
        before = proc_data(app.pid, tree)
        start = time.monotonic()
        time.sleep(4)
        elapsed = time.monotonic() - start
        after = proc_data(app.pid, tree, include_pss=True)
        result = {"elapsed_s": elapsed, "cpu_s": after["cpu_s"] - before["cpu_s"],
                  "rss_mib": after["rss_mib"], "pss_mib": after["pss_mib"]}
        if page is None:
            result["frames"] = frames() - before_count
        else:
            after_metric = metric()
            for name in ("LayoutCount", "RecalcStyleCount"):
                result[name] = after_metric.get(name, 0) - before_metric.get(name, 0)
        return result

    def patch(self, geometry, box):
        left, top, _, _ = geometry
        x, y, width, height = box
        return self.outer.image(*self.coords(left + x, top + y), width, height)

    def measure(self, app, tree, inject, capture, correct, before):
        resources = proc_data(app.pid, tree)
        first_change = None
        started = time.monotonic()
        inject()
        deadline = started + 15
        while time.monotonic() < deadline:
            sample = capture()
            now = time.monotonic()
            if first_change is None and sample != before:
                first_change = (now - started) * 1000
            if correct(sample):
                final = proc_data(app.pid, tree)
                return {"ms": (now - started) * 1000, "first_change_ms": first_change,
                        "cpu_ms": (final["cpu_s"] - resources["cpu_s"]) * 1000,
                        "rss_mib": final["rss_mib"]}
            time.sleep(.005)
        raise RuntimeError(f"No correct visible state in {time.monotonic() - started:.1f} seconds")

    def maximized_geometry(self, wid):
        x, y, width, height = self.inner.geometry(wid)
        if x == 0 and width == OUTPUT_WIDTH and y + height == OUTPUT_HEIGHT:
            return x, y, width, height
        return None

    def gtk_table_top(self, geometry):
        # W7 paints the fixed header grey and the table body white. Verify
        # eight distinct glyphs in the first column before using the boundary.
        height = geometry[3]
        raw = self.patch(geometry, (300, 0, 1, height)).tobytes()
        stripe = [raw[offset:offset + 3] for offset in range(0, len(raw), 3)]
        grey, white = bytes((240, 240, 240)), bytes((255, 255, 255))
        for y in range(height // 2, height - 8 * ROW_HEIGHT + 1):
            if stripe[y] != white or stripe[y - 1] == white or stripe[y - 6:y - 2] != [grey] * 4:
                continue
            symbols = set()
            for offset in range(0, 8 * ROW_HEIGHT, ROW_HEIGHT):
                digits = glyphs(self.patch(geometry, (88, y + offset, 108, ROW_HEIGHT)))
                if len(digits) != 1:
                    break
                symbols.add(digits[0])
            if len(symbols) == 8:
                return y
        return None

    def maximize_samples(self, app, host, wid, count, logfile, page):
        initial = self.inner.geometry(wid)
        small_frame = f"AILA_GUI_PRESENT {initial[2]} {initial[3]}"

        def presentations():
            return logfile.read_text().splitlines().count(small_frame)

        boxes = ((25, 28, 250, 58), (42, 309, 480, 128), (738, 1112, 360, 90))
        if page is not None:
            # Chromium can re-rasterize rounded corners during resize. Sample
            # the title, button interiors and status separately when restoring.
            boxes = ((25, 28, 250, 58), (42, 309, 480, 42), (67, 368, 454, 33),
                     (42, 409, 480, 28), (738, 1112, 360, 90))

        def restored_pixels():
            geometry = self.inner.geometry(wid)
            return tuple(self.patch(geometry, box).tobytes() for box in boxes)

        if page is None:
            wait_for(presentations, "initial GTK presentation")
        else:
            wait_for_browser_viewport(page, initial, "initial")
        time.sleep(.20)
        initial_frame = restored_pixels()
        self.inner.maximize(wid)
        geometry = wait_for(lambda: self.maximized_geometry(wid), f"{host} maximize")
        if page is None:
            frame = f"AILA_GUI_PRESENT {geometry[2]} {geometry[3]}"
            wait_for(lambda: frame in logfile.read_text().splitlines(), "full-size GTK presentation")
            row_top = wait_for(lambda: self.gtk_table_top(geometry), "the visible GTK table at 2×")
        else:
            wait_for_browser_viewport(page, geometry, "maximized")
            row_top = round(page.evaluate(
                "document.getElementById('sample-row-1').getBoundingClientRect().top * devicePixelRatio"
            ))
            wait_for(lambda: len(glyphs(self.patch(geometry, (88, row_top, 108, ROW_HEIGHT)))) == 1,
                     "the visible Chromium table at 2×")
        time.sleep(.30)
        patches = ((1880, 410, 260, 100), (3690, geometry[3] - 162, 125, 100),
                   (82, row_top - 44, 185, 140))

        def capture():
            return tuple(self.patch(geometry, box).tobytes() for box in patches)

        if self.reference and page is None:
            with Image.open(self.reference) as opened:
                reference = opened.convert("RGB")
            assert reference.size == geometry[2:], (reference.size, geometry)
            expected = tuple(reference.crop((x, y, x + width, y + height)).tobytes()
                             for x, y, width, height in patches)
            try:
                wait_for(lambda: capture() == expected, "candidate reference pixels after maximize")
            except RuntimeError as error:
                self.capture(wid, f"{host}-maximize-reference-failure")
                raise error
        else:
            expected = capture()
        samples = []
        for _ in range(count):
            previous = presentations() if page is None else 0
            self.inner.maximize(wid, False)
            wait_for(lambda: self.inner.geometry(wid)[2:] == initial[2:], f"{host} restored geometry")
            if page is None:
                wait_for(lambda: presentations() > previous, "new GTK restored presentation")
            else:
                wait_for_browser_viewport(page, initial, "restored")
            wait_for(lambda: restored_pixels() == initial_frame, f"{host} restored pixels")
            before = capture()
            assert before != expected, (host, "restore kept the maximized pixels")
            samples.append(self.measure(app, host == "browser", lambda: self.inner.maximize(wid),
                                        capture, lambda image: image == expected, before))
            assert self.inner.geometry(wid) == geometry
            time.sleep(.35)
        return samples, geometry, row_top

    def click_at(self, wid, x, y):
        self.move(wid, x, y)
        time.sleep(.15)
        self.outer.button(1, True)
        time.sleep(.10)

    def click_samples(self, app, host, wid, geometry, count, page):
        box = (56, 362, 310, 38)
        capture = lambda: self.patch(geometry, box).tobytes()
        ready = capture()
        self.click_at(wid, 160, 328)
        self.outer.button(1, False)
        executed = wait_for(lambda: updated if (updated := capture()) != ready else None,
                            f"{host} first command")
        samples = []
        state = 1
        for _ in range(count):
            self.click_at(wid, 160, 328)
            expected = ready if state else executed
            previous = executed if state else ready
            sample = self.measure(app, host == "browser", lambda: self.outer.button(1, False),
                                  capture, lambda image: image == expected, previous)
            state = 1 - state
            if page is not None:
                page.expect(str(state), "document.getElementById('command-result').dataset.ailaState")
            samples.append(sample)
        return samples

    def popup_samples(self, app, host, wid, geometry, count, page):
        # These client coordinates locate the W7 Windows link and the two
        # buttons in the modeless dialog fixture at the benchmark viewport.
        opener = (180, 1006)
        closer = (3510, 267)
        areas = ((3180, 127, 180, 31), (3180, 319, 320, 31))
        state = "document.getElementById('modeless-popup').dataset.open"

        def patches():
            return tuple(self.patch(geometry, box) for box in areas)

        def capture():
            return tuple(part.tobytes() for part in patches())

        def check_browser(opened):
            if page is not None:
                page.expect("true" if opened else "false", state)
                if opened:
                    page.expect("Просмотр открыт", "document.querySelector('#modeless-popup [role=status]').textContent")
                else:
                    page.expect("Закрыто", "document.getElementById('popup-result').textContent")
                    page.expect("open-modeless", "document.activeElement.id")

        def evidence(name):
            for label, part in zip(("title", "status"), patches()):
                part.save(self.output / f"{host}-popup-{name}-{label}.png")

        title_box = (35, 22, 280, 52)
        top = self.patch(geometry, title_box).tobytes()
        self.click_at(wid, 557, 110)
        self.outer.button(1, False)
        wait_for(lambda: self.patch(geometry, title_box).tobytes() != top, f"{host} Windows section")
        wait_for(lambda: all(not glyphs(part) for part in patches()), f"{host} closed popup regions")
        closed = capture()

        self.click_at(wid, *opener)
        self.outer.button(1, False)
        wait_for(lambda: tuple(len(glyphs(part)) for part in patches()) == (8, 15),
                 f"{host} visible popup title and status")
        check_browser(True)
        opened = capture()
        evidence("open")

        self.click_at(wid, *closer)
        self.outer.button(1, False)
        wait_for(lambda: capture() == closed, f"{host} popup warming close")
        check_browser(False)
        evidence("closed")

        opening, closing = [], []
        for _ in range(count):
            for point, expected, is_open, samples in ((opener, opened, True, opening),
                                                       (closer, closed, False, closing)):
                self.click_at(wid, *point)
                before = capture()
                assert before != expected, (host, is_open, "popup already in expected state")
                samples.append(self.measure(app, host == "browser", lambda: self.outer.button(1, False),
                                            capture, lambda image: image == expected, before))
                check_browser(is_open)
        return opening, closing

    def table_samples(self, app, host, wid, geometry, row_top, count, page):
        x = 660
        samples = []
        selection = bytes((195, 227, 251)) * 16
        background = bytes((255, 255, 255)) * 16

        def patch(row):
            return (x + 80, row_top + (row - 1) * ROW_HEIGHT + 23, 4, 4)

        def capture():
            return tuple(self.patch(geometry, patch(row)).tobytes() for row in (2, 4))

        for index in range(count):
            row = (2, 4)[index % 2]
            expected = (selection, background) if row == 2 else (background, selection)
            before = capture()
            self.click_at(wid, x, row_top + (row - 1) * ROW_HEIGHT + ROW_HEIGHT // 2)
            samples.append(self.measure(app, host == "browser", lambda: self.outer.button(1, False),
                                        capture, lambda image: image == expected, before))
            if page is not None:
                page.expect("true", f"document.getElementById('sample-row-{row}').getAttribute('aria-selected')")
        # Clear the coloured sampling rows by selecting row 8 before recording glyphs.
        self.click_at(wid, x, row_top + 7 * ROW_HEIGHT + ROW_HEIGHT // 2)
        self.outer.button(1, False)
        wait_for(lambda: capture() == (background, background), f"{host} row 8 selection")
        return samples

    def browser_scroll(self, page, steps, direction, x, y, interval):
        for index in range(steps):
            request_id = page.next_id
            page.next_id += 1
            page.socket.send(json.dumps({
                "id": request_id, "method": "Input.dispatchMouseEvent",
                "params": {"type": "mouseWheel", "x": x / 2, "y": y / 2,
                           "deltaX": 0, "deltaY": direction * 40, "buttons": 0}
            }))
            if interval and index + 1 < steps:
                time.sleep(interval)

    def wheel_samples(self, app, host, wid, geometry, jitter, row_top, steps, count, page):
        column = 88
        table_x = 1220
        table_y = row_top + 132
        full_row = 1 + math.ceil(steps * 40 / 24)
        shift = (24 * (full_row - 1) - steps * 40) * 2
        initial_patch_box = (column, row_top, 108, 132)
        evidence_box = (column, row_top + shift, 108, 96)
        initial = self.patch(geometry, initial_patch_box).tobytes()
        initial_evidence = self.patch(geometry, evidence_box).tobytes()
        alphabet = {}
        shapes = {}
        offsets = {}
        for row in range(1, 9):
            patch = self.patch(geometry, (column, row_top + (row - 1) * 48, 108, 48))
            patterns = glyphs(patch)
            assert len(patterns) == 1, (host, row, [sizes for sizes, data in patterns])
            alphabet[patterns[0]] = str(row)
            shapes[str(row)] = glyph_shape(patterns[0])
            offsets[str(row)] = glyph_top(patch)
        assert len(alphabet) == 8
        self.move(wid, table_x, table_y)
        time.sleep(.20)

        def capture():
            return self.patch(geometry, evidence_box)

        def observed_rows(image):
            candidates = [image.crop((0, offset, image.width, offset + 48)) for offset in (0, 48)]
            return ["".join(recognize(shape, alphabet, shapes) for shape in glyphs(row)) for row in candidates]

        expected = [str(full_row), str(full_row + 1)]
        expected_offsets = [min(offsets[digit] for digit in number) for number in expected]

        def exact_rows(image):
            if observed_rows(image) != expected:
                return False
            actual = [glyph_top(image.crop((0, y, image.width, y + 48))) for y in (0, 48)]
            return all(abs(a - b) <= 1 for a, b in zip(actual, expected_offsets))

        def dispatch(direction):
            if page is None:
                for index in range(steps):
                    self.outer.click(5 if direction > 0 else 4)
                    if jitter and index + 1 < steps:
                        time.sleep(jitter)
            else:
                self.browser_scroll(page, steps, direction, table_x, table_y, jitter)

        def checked_scroll():
            if page is not None:
                page.expect(40 * steps, "document.getElementById('data-viewport').scrollTop")
                page.expect(full_row, """
                    (() => {
                      const minimum = document.getElementById('data-number').getBoundingClientRect().bottom;
                      return Number([...document.querySelectorAll('#data-rows tr[data-row]')]
                            .find(row => row.getBoundingClientRect().top >= minimum - 0.1).dataset.row);
                    })()
                """)

        dispatch(1)
        try:
            moved = wait_for(lambda: image if exact_rows(image := capture()) else None,
                             f"{host} wheel {steps} expected rows {expected}", timeout=15)
        except RuntimeError as error:
            self.capture(wid, f"{host}-wheel{steps}-failure")
            observed = observed_rows(capture())
            print(host, steps, "observed", observed,
                  "browser scrollTop", page.evaluate("document.getElementById('data-viewport').scrollTop")
                  if page is not None else None, flush=True)
            raise error
        checked_scroll()
        moved.save(self.output / f"{host}-wheel{steps}-numbers.png")
        golden = moved.tobytes()
        assert golden != initial_evidence
        samples = []
        for _ in range(count):
            dispatch(-1)
            wait_for(lambda: self.patch(geometry, initial_patch_box).tobytes() == initial,
                     f"{host} reset after {steps} wheel events")
            if page is not None:
                page.expect(0, "document.getElementById('data-viewport').scrollTop")
            time.sleep(.18)
            sample = self.measure(app, host == "browser", lambda: dispatch(1),
                                  lambda: capture().tobytes(), lambda image: image == golden, initial_evidence)
            assert observed_rows(capture()) == expected
            checked_scroll()
            sample["first_full_row"] = full_row
            samples.append(sample)
        dispatch(-1)
        wait_for(lambda: self.patch(geometry, initial_patch_box).tobytes() == initial,
                 f"{host} reset after wheel benchmark")
        if page is not None:
            page.expect(0, "document.getElementById('data-viewport').scrollTop")
        return samples

    def measure_host(self, app, host, logfile, count, page=None):
        wid = wait_for(lambda: window("Aila UI"), f"{host} window")
        self.start_window(wid)
        initial_geometry = self.inner.geometry(wid)
        resized, geometry, row_top = self.maximize_samples(app, host, wid, count, logfile, page)
        self.capture(wid, f"{host}-maximized")
        if page is not None:
            page.call("Performance.enable")
        rest = self.idle(app, page is not None, logfile, page)
        result = {"initial_geometry": initial_geometry, "maximized_geometry": geometry,
                  "idle": rest, "maximize": resized, "status": "partial"}
        destination = self.output / f"{host}.json"

        def store(key, value):
            result[key] = value
            destination.write_text(json.dumps(result, indent=2))

        store("maximize", resized)
        print(host, "maximized", initial_geometry, geometry, "idle", rest, flush=True)
        print(host, "maximize", [round(sample["ms"], 1) for sample in resized], flush=True)
        clicked = self.click_samples(app, host, wid, geometry, count, page)
        store("command", clicked)
        print(host, "command", [round(sample["ms"], 1) for sample in clicked], flush=True)
        table_clicked = self.table_samples(app, host, wid, geometry, row_top, count, page)
        store("table-click", table_clicked)
        print(host, "table click", [round(sample["ms"], 1) for sample in table_clicked], flush=True)
        wheel = self.wheel_samples(app, host, wid, geometry, 0, row_top, 1, count, page)
        store("wheel", wheel)
        print(host, "table wheel", [round(sample["ms"], 1) for sample in wheel], flush=True)
        burst = self.wheel_samples(app, host, wid, geometry, .005, row_top, 7, count, page)
        store("wheel-burst", burst)
        print(host, "table burst", [round(sample["ms"], 1) for sample in burst], flush=True)
        time.sleep(.65)
        store("idle-after", self.idle(app, page is not None, logfile, page))
        opening, closing = self.popup_samples(app, host, wid, geometry, count, page)
        store("popup-open", opening)
        store("popup-close", closing)
        print(host, "popup open", [round(sample["ms"], 1) for sample in opening], flush=True)
        print(host, "popup close", [round(sample["ms"], 1) for sample in closing], flush=True)
        store("status", "complete")
        return result


def load_browser_helpers():
    directory = ROOT / "native/aila-ui-browser"
    sys.path.insert(0, str(directory))
    spec = spec_from_file_location("browser_helpers", directory / "check-browser.py")
    helpers = module_from_spec(spec)
    spec.loader.exec_module(helpers)
    return helpers


def run_browser(bench, config):
    helpers = load_browser_helpers()
    server_log = bench.output / "server.log"
    with process([config["server"], "--web", config["wasm"]], server_log, cwd=config["source"]):
        def local_url():
            match = re.search(r"^http://127\.0\.0\.1:[0-9]+/$", server_log.read_text(), re.M)
            return match.group() if match else None

        url = wait_for(local_url, "local catalog URL")
        profile = bench.output / "chromium-profile"
        chrome = bench.output / "chromium.log"
        command_line = [
            config["browser"], "--ozone-platform=x11", "--force-device-scale-factor=2",
            "--no-proxy-server", "--no-first-run", "--disable-background-networking",
            "--remote-debugging-port=0", f"--user-data-dir={profile}", f"--app={url}",
        ]
        with process(command_line, chrome) as app, closing(helpers.debug_socket(profile)) as socket:
            page = helpers.DevTools(socket)
            page.expect("true", "document.documentElement.dataset.ailaReady")
            return bench.measure_host(app, "browser", chrome, config["samples"], page)


def main():
    config = json.loads(Path(os.environ["AILA_UI_PERF_CONFIG"]).read_text())
    output = Path(config["output"])
    reference = Path(config["reference"]) if config["reference"] else None
    bench = Bench(output, reference)
    gtk_result = None
    if config["host"] in ("gtk", "both"):
        log = output / "gtk.trace"
        environment = dict(os.environ, GDK_BACKEND="x11", GDK_SCALE="2", AILA_GUI_TRACE_PRESENT="1")
        with process([config["gtk_program"], "--window"], log, cwd=config["source"], env=environment) as app:
            gtk_result = bench.measure_host(app, "gtk", log, config["samples"])
    if config["host"] in ("browser", "both"):
        browser_result = run_browser(bench, config)
        if gtk_result:
            for geometry in ("initial_geometry", "maximized_geometry"):
                assert gtk_result[geometry][2:] == browser_result[geometry][2:], (
                    geometry, gtk_result[geometry], browser_result[geometry]
                )
    print("PASS verified visible results for all requested hosts", flush=True)
    (output / "complete").touch()


if __name__ == "__main__":
    main()
