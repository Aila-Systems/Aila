#!/usr/bin/env python3
from contextlib import contextmanager, closing
from importlib.util import module_from_spec, spec_from_file_location
import json
import math
import os
from pathlib import Path
import re
import select
import signal
import statistics
import subprocess
import sys
import time

from PIL import Image

from x11_surface import Display


ROOT = Path(__file__).resolve().parents[2]
ROW_HEIGHT_CSS = 24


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


def wait_for_browser_viewport(page, geometry, state, expected_scale):
    width, height = geometry[2:]
    viewport = "[innerWidth, innerHeight, devicePixelRatio]"
    # Chromium can round a fractional output by one CSS pixel after resize.
    tolerance = expected_scale if expected_scale % 1 else 1

    def matches():
        css_width, css_height, scale = page.evaluate(viewport)
        return (scale == expected_scale and abs(css_width * scale - width) <= tolerance
                and abs(css_height * scale - height) <= tolerance)

    try:
        wait_for(matches, f"Chromium {state} viewport at {expected_scale:g}×")
    except RuntimeError as error:
        raise RuntimeError(f"{error}. CSS viewport and scale {page.evaluate(viewport)}, X11 client {(width, height)}") from error


def window(title):
    ids = command("xdotool", "search", "--onlyvisible", "--name", f"^{title}$", fail=False).splitlines()
    return int(ids[-1]) if ids else None


@contextmanager
def process(args, log, *, capture_stdout=False, **kwargs):
    with log.open("wb") as stream:
        stdout = subprocess.PIPE if capture_stdout else stream
        stderr = stream if capture_stdout else subprocess.STDOUT
        child = subprocess.Popen(args, stdout=stdout, stderr=stderr, start_new_session=True, **kwargs)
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


def glyph_mask(image, threshold=110):
    return image.convert("L").point(lambda value: 255 if value < threshold else 0)


def glyphs(image, threshold=110):
    mask = glyph_mask(image, threshold)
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


def glyph_top(image, threshold=110):
    return glyph_mask(image, threshold).getbbox()[1]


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
    def __init__(self, output, reference=None, scale=2):
        self.output = output
        self.reference = reference
        self.scale = scale
        self.output_size = self.pixels(1920, 1080)
        self.row_height = self.pixel(ROW_HEIGHT_CSS)
        self.inner = Display(os.environ["DISPLAY"])
        self.outer = Display(os.environ["AILA_PARITY_OUTER_DISPLAY"])
        geometry = wait_for(lambda: next((geo for geo in map(self.outer.geometry, self.outer.children())
                                          if geo[2:] == self.output_size), None), "nested KWin output")
        self.offset = geometry[:2]

    def pixel(self, value):
        return round(value * self.scale)

    def pixels(self, *values):
        return tuple(self.pixel(value) for value in values)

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
        width, height = self.pixels(680, 740)
        # KWin can start Chromium vertically maximized on the 1080p output.
        self.inner.maximize(window_id, False)
        command("xdotool", "windowactivate", "--sync", window_id)
        command("xdotool", "windowsize", "--sync", window_id, width, height)
        command("xdotool", "windowmove", window_id, 64, 64)
        time.sleep(1)
        actual = self.inner.geometry(window_id)[2:]
        assert actual == (width, height), ("initial client size", (width, height), actual)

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
        if x == 0 and (width, y + height) == self.output_size:
            return x, y, width, height
        return None

    def gtk_table_top(self, geometry):
        # W7 paints the fixed header grey and the table body white. Verify
        # eight distinct glyphs in the first column before using the boundary.
        height = geometry[3]
        raw = self.patch(geometry, (self.pixel(150), 0, 1, height)).tobytes()
        stripe = [raw[offset:offset + 3] for offset in range(0, len(raw), 3)]
        grey, white = bytes((240, 240, 240)), bytes((255, 255, 255))
        start, end = self.pixels(3, 1)
        for y in range(height // 2, height - 8 * self.row_height + 1):
            if stripe[y] != white or stripe[y - 1] == white or stripe[y - start:y - end] != [grey] * (start - end):
                continue
            symbols = set()
            for offset in range(0, 8 * self.row_height, self.row_height):
                digits = glyphs(self.patch(geometry, (self.pixel(44), y + offset, self.pixel(54), self.row_height)))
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

        boxes = ((12.5, 14, 125, 29), (21, 154.5, 240, 64), (369, 556, 180, 45))
        if page is not None:
            # Chromium can re-rasterize rounded corners during resize. Sample
            # the title, button interiors and status separately when restoring.
            # At fractional scales the adjacent controls can also shift by
            # rounding, while the selected navigation row stays in place.
            navigation_width = 56 if self.scale % 1 else 180
            boxes = ((12.5, 14, 125, 29), (21, 154.5, 240, 21), (33.5, 184, 227, 16.5),
                     (21, 204.5, 240, 14), (369, 556, navigation_width, 45))
        boxes = tuple(self.pixels(*box) for box in boxes)

        def restored_pixels():
            geometry = self.inner.geometry(wid)
            if geometry[2:] != initial[2:]:
                return None
            return tuple(self.patch(geometry, box).tobytes() for box in boxes)

        if page is None:
            wait_for(presentations, "initial GTK presentation")
        else:
            wait_for_browser_viewport(page, initial, "initial", self.scale)
        time.sleep(.20)
        initial_frame = wait_for(restored_pixels, f"{host} initial pixels")
        self.inner.maximize(wid)
        geometry = wait_for(lambda: self.maximized_geometry(wid), f"{host} maximize")
        if page is None:
            frame = f"AILA_GUI_PRESENT {geometry[2]} {geometry[3]}"
            wait_for(lambda: frame in logfile.read_text().splitlines(), "full-size GTK presentation")
            row_top = wait_for(lambda: self.gtk_table_top(geometry), f"the visible GTK table at {self.scale:g}×")
        else:
            wait_for_browser_viewport(page, geometry, "maximized", self.scale)
            row_top = round(page.evaluate(
                "document.getElementById('sample-row-1').getBoundingClientRect().top * devicePixelRatio"
            ))
            table_patch = (self.pixel(44), row_top, self.pixel(54), self.row_height)
            wait_for(lambda: len(glyphs(self.patch(geometry, table_patch))) == 1,
                     f"the visible Chromium table at {self.scale:g}×")
        time.sleep(.30)
        patches = (self.pixels(940, 205, 130, 50),
                   (self.pixel(1845), geometry[3] - self.pixel(81), self.pixel(62.5), self.pixel(50)),
                   (self.pixel(41), row_top - self.pixel(22), self.pixel(92.5), self.pixel(70)))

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
        restore_samples = []
        for _ in range(count):
            previous = presentations() if page is None else 0
            try:
                restore_samples.append(self.measure(app, host == "browser", lambda: self.inner.maximize(wid, False),
                                                    restored_pixels, lambda image: image == initial_frame, None))
            except RuntimeError:
                self.capture(wid, f"{host}-restore-failure")
                for index, (box, pixels) in enumerate(zip(boxes, initial_frame)):
                    Image.frombytes("RGB", box[2:], pixels).save(self.output / f"{host}-restore-expected-{index}.png")
                    self.patch(self.inner.geometry(wid), box).save(self.output / f"{host}-restore-observed-{index}.png")
                if page is not None:
                    print(host, "restored CSS viewport", page.evaluate("[innerWidth, innerHeight, devicePixelRatio]"), flush=True)
                raise
            if page is None:
                wait_for(lambda: presentations() > previous, "new GTK restored presentation")
            else:
                wait_for_browser_viewport(page, initial, "restored", self.scale)
            before = capture()
            assert before != expected, (host, "restore kept the maximized pixels")
            samples.append(self.measure(app, host == "browser", lambda: self.inner.maximize(wid),
                                        capture, lambda image: image == expected, before))
            assert self.inner.geometry(wid) == geometry
            time.sleep(.35)
        return samples, restore_samples, geometry, row_top

    def click_at(self, wid, x, y):
        self.move(wid, x, y)
        time.sleep(.15)
        self.outer.button(1, True)
        time.sleep(.10)

    def click_samples(self, app, host, wid, geometry, count, page):
        box = self.pixels(28, 181, 155, 19)
        capture = lambda: self.patch(geometry, box).tobytes()
        ready = capture()
        self.click_at(wid, *self.pixels(80, 164))
        self.outer.button(1, False)
        executed = wait_for(lambda: updated if (updated := capture()) != ready else None,
                            f"{host} first command")
        samples = []
        state = 1
        for _ in range(count):
            self.click_at(wid, *self.pixels(80, 164))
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
        # The Windows section scrolls to the bottom of the document. Its
        # opener stays the same distance from the bottom of the client.
        opener = (self.pixel(90), geometry[3] - self.pixel(563))
        closer = self.pixels(1755, 133.5)
        areas = (self.pixels(1590, 63.5, 90, 15.5), self.pixels(1590, 159.5, 160, 15.5))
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

        def visible_popup():
            images = patches()
            counts = tuple(len(glyphs(part)) for part in images)
            if self.scale == 2:
                return counts == (8, 15)
            # At lower scales, hinting can split strokes into extra vertical
            # groups. Check both rendered lines against their CSS text extents.
            for image, count, minimum_groups, width in zip(images, counts, (7, 13), (60, 100.5)):
                bounds = glyph_mask(image, 135).getbbox()
                if bounds is None or count < minimum_groups:
                    return False
                left, top, right, bottom = bounds
                if abs((right - left) / self.scale - width) > 4 or not 8 <= (bottom - top) / self.scale <= 14:
                    return False
            return True

        title_box = self.pixels(17.5, 11, 140, 26)
        top = self.patch(geometry, title_box).tobytes()
        self.click_at(wid, *self.pixels(278.5, 55))
        self.outer.button(1, False)
        wait_for(lambda: self.patch(geometry, title_box).tobytes() != top, f"{host} Windows section")
        wait_for(lambda: all(not glyphs(part) for part in patches()), f"{host} closed popup regions")
        closed = capture()

        self.click_at(wid, *opener)
        self.outer.button(1, False)
        try:
            wait_for(visible_popup, f"{host} visible popup title and status")
        except RuntimeError:
            self.capture(wid, f"{host}-popup-failure")
            evidence("failure")
            print(host, "popup glyph groups", [len(glyphs(part)) for part in patches()], flush=True)
            raise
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
        x = self.pixel(330)
        samples = []
        side = self.pixel(2)
        selection = bytes((195, 227, 251)) * (side * side)
        background = bytes((255, 255, 255)) * (side * side)

        def patch(row):
            return (x + self.pixel(40), row_top + (row - 1) * self.row_height + self.pixel(11.5), side, side)

        def capture():
            return tuple(self.patch(geometry, patch(row)).tobytes() for row in (2, 4))

        for index in range(count):
            row = (2, 4)[index % 2]
            expected = (selection, background) if row == 2 else (background, selection)
            before = capture()
            self.click_at(wid, x, row_top + (row - 1) * self.row_height + self.row_height // 2)
            samples.append(self.measure(app, host == "browser", lambda: self.outer.button(1, False),
                                        capture, lambda image: image == expected, before))
            if page is not None:
                page.expect("true", f"document.getElementById('sample-row-{row}').getAttribute('aria-selected')")
        # Clear the coloured sampling rows by selecting row 8 before recording glyphs.
        self.click_at(wid, x, row_top + 7 * self.row_height + self.row_height // 2)
        self.outer.button(1, False)
        wait_for(lambda: capture() == (background, background), f"{host} row 8 selection")
        return samples

    def browser_scroll(self, page, steps, direction, x, y, interval):
        for index in range(steps):
            request_id = page.next_id
            page.next_id += 1
            page.socket.send(json.dumps({
                "id": request_id, "method": "Input.dispatchMouseEvent",
                "params": {"type": "mouseWheel", "x": x / self.scale, "y": y / self.scale,
                           "deltaX": 0, "deltaY": direction * 40, "buttons": 0}
            }))
            if interval and index + 1 < steps:
                time.sleep(interval)

    def page_wheel_samples(self, app, host, wid, geometry, count, page):
        wheel_x, wheel_y = self.pixels(800, 150)
        if page is not None:
            wheel_x, wheel_y = self.pixels(*page.evaluate("""
                (() => {
                  const box = document.querySelector('#input h2').getBoundingClientRect();
                  return [box.x + box.width / 2, box.y + box.height / 2];
                })()
            """))
        boxes = (self.pixels(24, 166, 230, 52), self.pixels(32, 309, 270, 100))
        css_delta = 40

        def capture(offset=0):
            return tuple(self.patch(geometry, (x, y + offset, width, height)).tobytes()
                         for x, y, width, height in boxes)

        def dispatch(direction):
            if page is None:
                self.outer.click(5 if direction > 0 else 4)
            else:
                self.browser_scroll(page, 1, direction, wheel_x, wheel_y, 0)

        self.move(wid, wheel_x, wheel_y)
        self.outer.click()
        time.sleep(.20)
        initial = capture()
        expected = capture(self.pixel(css_delta))
        assert initial != expected, (host, "page samples do not distinguish the calibrated scroll")
        if page is not None:
            page.expect(0, "window.scrollY")
            page.evaluate("""
                addEventListener('wheel', event => { window.catalogWheelProbe = [event.deltaY, event.target.nodeName]; },
                                 {capture: true, passive: true, once: true})
            """)
        dispatch(1)
        try:
            wait_for(lambda: capture() == expected, f"{host} page wheel calibration pixels")
        except RuntimeError:
            self.capture(wid, f"{host}-page-wheel-calibration-failure")
            if page is not None:
                print(host, "wheel calibration", page.evaluate("""
                    [window.catalogWheelProbe ?? null, window.scrollY, document.scrollingElement.scrollHeight, innerHeight,
                     getComputedStyle(document.scrollingElement).overflowY]
                """), flush=True)
            raise
        if page is not None:
            page.expect(css_delta, "window.scrollY")
        dispatch(-1)
        wait_for(lambda: capture() == initial, f"{host} reset after page wheel calibration")
        if page is not None:
            page.expect(0, "window.scrollY")
        time.sleep(.35)
        samples = []
        for sample_index in range(count):
            try:
                sample = self.measure(app, host == "browser", lambda: dispatch(1),
                                      capture, lambda image: image == expected, initial)
            except RuntimeError:
                self.capture(wid, f"{host}-page-wheel-failure")
                for patch_index, (box, pixels, observed) in enumerate(zip(boxes, expected, capture())):
                    Image.frombytes("RGB", box[2:], pixels).save(self.output / f"{host}-page-wheel-expected-{patch_index}.png")
                    Image.frombytes("RGB", box[2:], observed).save(self.output / f"{host}-page-wheel-observed-{patch_index}.png")
                if page is not None:
                    print(host, "page wheel sample", sample_index + 1, "scrollY", page.evaluate("window.scrollY"), flush=True)
                raise
            if page is not None:
                page.expect(css_delta, "window.scrollY")
            sample["scroll_css_px"] = css_delta
            samples.append(sample)
            dispatch(-1)
            wait_for(lambda: capture() == initial, f"{host} reset after page wheel")
            if page is not None:
                page.expect(0, "window.scrollY")
            time.sleep(.35)
        return samples

    def theme_samples(self, app, host, wid, geometry, count, page):
        boxes = (self.pixels(4, 195, 2, 2), self.pixels(23, 195, 2, 2))
        themes = (("w10-dark", 220, ("1d1d1d", "272727")), ("w7", 40, ("f0f0f0", "ffffff")))
        samples = ([], [])

        def capture():
            return tuple(self.patch(geometry, box).tobytes() for box in boxes)

        for index in range(count + 1):
            for result, (theme, x, colors) in zip(samples, themes):
                expected = tuple(bytes.fromhex(color) * (box[2] * box[3]) for box, color in zip(boxes, colors))
                point = self.pixels(x, 82)
                if page is not None:
                    point = self.pixels(*page.evaluate(f"""
                        (() => {{
                          const box = document.querySelector('[data-aila-theme-id="{theme}"]').getBoundingClientRect();
                          return [box.x + box.width / 2, box.y + box.height / 2];
                        }})()
                    """))
                self.click_at(wid, *point)
                before = capture()
                assert before != expected, (host, theme, "theme already active")
                try:
                    sample = self.measure(app, host == "browser", lambda: self.outer.button(1, False),
                                          capture, lambda image: image == expected, before)
                except RuntimeError:
                    self.capture(wid, f"{host}-theme-{theme}-failure")
                    print(host, "theme", theme, "sampled RGB", [pixels[:3].hex() for pixels in capture()], flush=True)
                    raise
                if page is not None:
                    page.expect(theme, "document.documentElement.getAttribute('data-aila-theme')")
                    page.expect("true", f"document.querySelector('[data-aila-theme-id=\"{theme}\"]').getAttribute('aria-pressed')")
                if index > 0:
                    result.append(sample)
        return samples

    def wheel_samples(self, app, host, wid, geometry, jitter, row_top, steps, count, page):
        column, table_x, width, near_rows = self.pixels(44, 610, 54, 66)
        table_y = row_top + near_rows
        full_row = 1 + math.ceil(steps * 40 / ROW_HEIGHT_CSS)
        shift = self.pixel(ROW_HEIGHT_CSS * (full_row - 1) - steps * 40)
        initial_patch_box = (column, row_top, width, near_rows)
        evidence_box = (column, row_top + shift, width, self.row_height * 2)
        initial = self.patch(geometry, initial_patch_box).tobytes()
        initial_evidence = self.patch(geometry, evidence_box).tobytes()
        alphabet = {}
        shapes = {}
        offsets = {}
        # A lighter mask keeps antialiased digit strokes at smaller
        # Chromium scales. Exclude the row boundary from that mask.
        digits_are_small = page is not None and self.scale < 2
        inset = self.pixel(1) if digits_are_small else 0
        threshold = 175 if digits_are_small else 110

        def inner_row(image, y=0):
            return image.crop((0, y + inset, image.width, y + self.row_height - inset))

        for row in range(1, 9):
            patch = inner_row(self.patch(geometry, (column, row_top + (row - 1) * self.row_height, width, self.row_height)))
            patterns = glyphs(patch, threshold)
            assert len(patterns) == 1, (host, row, [sizes for sizes, data in patterns])
            alphabet[patterns[0]] = str(row)
            shapes[str(row)] = glyph_shape(patterns[0])
            offsets[str(row)] = glyph_top(patch, threshold)
        assert len(alphabet) == 8
        self.move(wid, table_x, table_y)
        time.sleep(.20)

        def capture():
            return self.patch(geometry, evidence_box)

        def observed_rows(image):
            candidates = [inner_row(image, y) for y in (0, self.row_height)]
            return ["".join(recognize(shape, alphabet, shapes) for shape in glyphs(row, threshold)) for row in candidates]

        expected = [str(full_row), str(full_row + 1)]
        expected_offsets = [min(offsets[digit] for digit in number) for number in expected]

        def exact_rows(image):
            if observed_rows(image) != expected:
                return False
            actual = [glyph_top(inner_row(image, y), threshold) for y in (0, self.row_height)]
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
        resized, restored, geometry, row_top = self.maximize_samples(app, host, wid, count, logfile, page)
        self.capture(wid, f"{host}-maximized")
        if page is not None:
            page.call("Performance.enable")
        rest = self.idle(app, page is not None, logfile, page)
        result = {"scale": self.scale, "initial_geometry": initial_geometry, "maximized_geometry": geometry,
                  "idle": rest, "maximize": resized, "status": "partial"}
        destination = self.output / f"{host}.json"

        def store(key, value):
            result[key] = value
            destination.write_text(json.dumps(result, indent=2))

        store("restore", restored)
        print(host, "maximized", initial_geometry, geometry, "idle", rest, flush=True)
        print(host, "maximize", [round(sample["ms"], 1) for sample in resized], flush=True)
        print(host, "restore", [round(sample["ms"], 1) for sample in restored], flush=True)
        page_wheel = self.page_wheel_samples(app, host, wid, geometry, count, page)
        store("page-wheel", page_wheel)
        print(host, "page wheel", [round(sample["ms"], 1) for sample in page_wheel], flush=True)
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
        dark_theme, light_theme = self.theme_samples(app, host, wid, geometry, count, page)
        store("theme-dark", dark_theme)
        store("theme-light", light_theme)
        print(host, "theme dark", [round(sample["ms"], 1) for sample in dark_theme], flush=True)
        print(host, "theme light", [round(sample["ms"], 1) for sample in light_theme], flush=True)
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


def catalog_url(log):
    match = re.search(r"^http://127\.0\.0\.1:[0-9]+/$", log.read_text(), re.M)
    return match.group() if match else None


def browser_args(bench, config, url, profile):
    return [config["browser"], "--ozone-platform=x11", f"--force-device-scale-factor={bench.scale:g}",
            "--no-proxy-server", "--no-first-run", "--disable-background-networking",
            "--remote-debugging-port=0", f"--user-data-dir={profile}", f"--app={url}"]


def run_browser(bench, config):
    helpers = load_browser_helpers()
    server_log = bench.output / "server.log"
    with process([config["server"], "--web", config["wasm"]], server_log, cwd=config["source"]):
        url = wait_for(lambda: catalog_url(server_log), "local catalog URL")
        profile = bench.output / "chromium-profile"
        chrome = bench.output / "chromium.log"
        with process(browser_args(bench, config, url, profile), chrome) as app, closing(helpers.debug_socket(profile)) as socket:
            page = helpers.DevTools(socket)
            page.expect("true", "document.documentElement.dataset.ailaReady")
            return bench.measure_host(app, "browser", chrome, config["samples"], page)


@contextmanager
def catalogue_listener(config, log):
    started = time.monotonic()
    with process([config["server"], "--web", config["wasm"]], log,
                 capture_stdout=True, cwd=config["source"]) as server, server.stdout:
        readable, _, _ = select.select([server.stdout], [], [], 10)
        if not readable:
            raise RuntimeError(f"Timeout waiting for catalog listener, see {log}")
        url = server.stdout.readline().decode("ascii").strip()
        ready_ms = (time.monotonic() - started) * 1000
        if not re.fullmatch(r"http://127\.0\.0\.1:[0-9]+/", url):
            raise RuntimeError(f"Invalid catalog listener announcement {url!r}, see {log}")
        yield url, ready_ms


def initial_frame(bench, geometry):
    x, y, width, height = geometry
    x, y = bench.coords(x, y)
    return bench.outer.image(x, y, width, height)


def catalogue_launch(bench, config, host, name, reference=None, url=None, profile=None, browser_size=(680, 740)):
    wait_for(lambda: not window("Aila UI"), "previous catalog window to close")
    bench.outer.pointer(*bench.coords(bench.output_size[0] - 4, bench.output_size[1] - 4))
    log = bench.output / f"{name}.log"
    environment = None
    if host == "gtk":
        window_mode = "--window-150" if bench.scale == 1.5 else "--window"
        args = [config["gtk_program"], window_mode]
        environment = dict(os.environ, GDK_BACKEND="x11", GDK_SCALE=str(int(bench.scale)), AILA_GUI_TRACE_PRESENT="1")
    else:
        (profile / "DevToolsActivePort").unlink(missing_ok=True)
        args = browser_args(bench, config, url, profile) + [
            f"--window-size={browser_size[0]},{browser_size[1]}", "--window-position=64,64",
        ]
    boxes = tuple(bench.pixels(*box) for box in ((12.5, 14, 125, 29), (21, 154.5, 180, 64), (369, 556, 56, 45)))
    if reference is not None:
        expected = reference.tobytes()
        probes = tuple(reference.crop((x, y, x + w, y + h)).tobytes() for x, y, w, h in boxes)

    def size():
        candidate = bench.inner.geometry(wid)
        x, y, w, h = candidate
        if not (x >= 0 and y >= 0 and x + w <= bench.output_size[0] and y + h <= bench.output_size[1]):
            return None
        return candidate

    def title_window():
        if app.poll() is not None:
            raise RuntimeError(f"{name} exited with {app.returncode}, see {log}")
        return window("Aila UI")

    def matches():
        candidate = size()
        if candidate is None or candidate[2:] != reference.size:
            return None
        if not all(bench.patch(candidate, box).tobytes() == wanted for box, wanted in zip(boxes, probes)):
            return None
        image = initial_frame(bench, candidate)
        if image.tobytes() == expected:
            return candidate, image
        return None

    start = time.monotonic()
    with process(args, log, cwd=config["source"], env=environment) as app:
        spawned = time.monotonic()
        wid = wait_for(title_window, f"{name} visible Aila UI window", interval=.005)
        titled = time.monotonic()
        geometry = wait_for(size, f"{name} visible client geometry")
        if reference is not None:
            try:
                geometry, frame = wait_for(matches, f"{name} initial catalog pixels", interval=.005)
            except RuntimeError as error:
                if current := size():
                    initial_frame(bench, current).save(bench.output / f"{name}-mismatch.png")
                raise RuntimeError(f"{error}. Observed geometry {size()}, expected {reference.size}, see {log}") from error
            visible = time.monotonic()
            resources = proc_data(app.pid, host == "browser")

        if host == "gtk":
            def presented():
                dimensions = f"AILA_GUI_PRESENT {geometry[2]} {geometry[3]}"
                return dimensions in log.read_text().splitlines()
            wait_for(presented, f"{name} native catalog presentation")
        else:
            helpers = load_browser_helpers()
            with closing(helpers.debug_socket(profile)) as socket:
                page = helpers.DevTools(socket)
                page.expect(True, "document.readyState === 'complete' && document.documentElement.dataset.ailaReady === 'true'"
                            " && document.getElementById('command-result')?.dataset.ailaState === '0'")
                wait_for_browser_viewport(page, geometry, name, bench.scale)
        verified = time.monotonic()
        if reference is None:
            def complete_frame():
                candidate = size()
                if candidate is None or candidate[2:] != geometry[2:]:
                    return None
                for box in boxes:
                    darkest, lightest = bench.patch(candidate, box).convert("L").getextrema()
                    if darkest >= 150 or lightest <= 210:
                        return None
                return initial_frame(bench, candidate)
            previous = None
            unchanged_since = None

            def stable_frame():
                nonlocal previous, unchanged_since
                current = complete_frame()
                if current is None:
                    previous = None
                    return None
                pixels = current.tobytes()
                now = time.monotonic()
                if pixels != previous:
                    previous = pixels
                    unchanged_since = now
                    return None
                return current if now - unchanged_since >= .10 else None

            try:
                frame = wait_for(stable_frame, f"{name} stable title, controls and navigation")
            except RuntimeError as error:
                if current := size():
                    initial_frame(bench, current).save(bench.output / f"{name}-mismatch.png")
                raise RuntimeError(f"{error}. Observed geometry {size()}, see {log}") from error
            frame.save(bench.output / f"{name}.png")
            return frame, geometry
        frame.save(bench.output / f"{name}.png")
        return {"ms": (visible - start) * 1000, "spawn_ms": (spawned - start) * 1000,
                "catalog_window_ms": (titled - start) * 1000, "verified_ms": (verified - start) * 1000,
                "geometry": geometry, "cpu_ms": resources["cpu_s"] * 1000, "rss_mib": resources["rss_mib"],
                "image": f"{name}.png", "log": log.name}


def measure_launches(bench, config):
    hosts = [host for host in ("gtk", "browser") if config["host"] in (host, "both")]
    result = {"status": "partial", "scale": bench.scale, "requested_samples": config["samples"],
              "timed_interval": "before process creation to reference-matched visible client pixels",
              "fresh": "new GUI process and browser profile after untimed calibration, OS caches retained",
              "repeat": "new GUI process after first launch, reusing Chromium profile and running server",
              "server_ready": "before process creation to validated listener URL on stdout",
              "hosts": {host: {"fresh": [], "repeat": []} for host in hosts}}
    destination = bench.output / "launch.json"

    def save():
        destination.write_text(json.dumps(result, indent=2) + "\n")

    references = {}
    browser_size = (680, 740)
    save()
    for host in hosts:
        entry = result["hosts"][host]
        entry["reference"] = f"{host}-launch-reference.png"
        if host == "gtk":
            references[host], entry["initial_geometry"] = catalogue_launch(bench, config, host, "gtk-launch-reference")
        else:
            log = bench.output / "browser-launch-reference-server.log"
            with catalogue_listener(config, log) as (url, _):
                wanted = references["gtk"].size if "gtk" in references else bench.pixels(680, 740)
                for attempt in range(3):
                    profile = bench.output / f"launch-browser-reference-{attempt}"
                    references[host], entry["initial_geometry"] = catalogue_launch(bench, config, host,
                        "browser-launch-reference", url=url, profile=profile, browser_size=browser_size)
                    if references[host].size == wanted or attempt == 2:
                        break
                    browser_size = tuple(round(requested * target / actual)
                                         for requested, target, actual in zip(browser_size, wanted, references[host].size))
                entry["requested_window_size"] = browser_size
        save()

    if len(hosts) == 2:
        widths = [references[host].size[0] for host in hosts]
        result["same_client_width"] = widths[0] == widths[1]
        result["same_client_size"] = references["gtk"].size == references["browser"].size

    for trial in range(1, config["samples"] + 1):
        for host in hosts if trial % 2 else reversed(hosts):
            entry = result["hosts"][host]
            if host == "gtk":
                for mode in ("fresh", "repeat"):
                    entry[mode].append(catalogue_launch(bench, config, host, f"gtk-launch-{trial}-{mode}", references[host]))
            else:
                log = bench.output / f"browser-launch-{trial}-server.log"
                with catalogue_listener(config, log) as (url, ready_ms):
                    entry.setdefault("server_ready_ms", []).append(ready_ms)
                    profile = bench.output / f"launch-browser-profile-{trial}"
                    for mode in ("fresh", "repeat"):
                        entry[mode].append(catalogue_launch(bench, config, host, f"browser-launch-{trial}-{mode}",
                            references[host], url, profile, browser_size))
            save()
    distributions = {}
    for host, entry in result["hosts"].items():
        distributions[host] = {}
        for mode in ("fresh", "repeat"):
            latencies = sorted(sample["ms"] for sample in entry[mode])
            p50 = statistics.median(latencies)
            p95 = latencies[math.ceil(.95 * len(latencies)) - 1]
            distributions[host][mode] = (p50, p95)
            print(f"{host} {mode} visible p50/p95 {p50:.1f}/{p95:.1f} ms", flush=True)
    if len(hosts) == 2:
        result["comparison"] = {}
        for mode in ("fresh", "repeat"):
            p50, p95 = distributions["gtk"][mode]
            browser_p50, browser_p95 = distributions["browser"][mode]
            bounds = (.85 * browser_p50, .85 * browser_p95)
            verdict = "INVALID"
            if result["same_client_size"]:
                verdict = "PASS" if p50 <= bounds[0] and p95 <= bounds[1] else "FAIL"
            result["comparison"][mode] = {"status": verdict, "gtk_ms": (p50, p95), "limit_ms": bounds}
            print(f"launch {mode} {verdict} {p50:.1f}/{p95:.1f} ms, limits {bounds[0]:.1f}/{bounds[1]:.1f}", flush=True)
    result["status"] = "complete"
    save()
    return result


def main():
    config = json.loads(Path(os.environ["AILA_UI_PERF_CONFIG"]).read_text())
    output = Path(config["output"])
    reference = Path(config["reference"]) if config["reference"] else None
    bench = Bench(output, reference, config.get("scale", 2))
    display = {"width": bench.output_size[0], "height": bench.output_size[1], "refresh_hz": None}
    try:
        modes = subprocess.run(["xrandr", "--current"], capture_output=True, text=True, timeout=2, check=True).stdout
        refresh = re.search(r"\b([0-9]+(?:\.[0-9]+)?)\*", modes)
        if refresh is not None:
            display["refresh_hz"] = float(refresh.group(1))
        (output / "display-modes.log").write_text(modes)
    except (OSError, subprocess.SubprocessError) as error:
        (output / "display-modes.log").write_text(f"{error}\n")
    (output / "display.json").write_text(json.dumps(display, indent=2) + "\n")
    if config.get("launch"):
        measure_launches(bench, config)
        print("PASS verified visible catalog launches for all requested hosts", flush=True)
        (output / "complete").touch()
        return
    gtk_result = None
    if config["host"] in ("gtk", "both"):
        log = output / "gtk.trace"
        environment = dict(os.environ, GDK_BACKEND="x11", GDK_SCALE=str(int(bench.scale)), AILA_GUI_TRACE_PRESENT="1")
        window_mode = "--window-150" if bench.scale == 1.5 else "--window"
        with process([config["gtk_program"], window_mode], log, cwd=config["source"], env=environment) as app:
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
