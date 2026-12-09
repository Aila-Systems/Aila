#!/usr/bin/env python3
from dataclasses import dataclass
from pathlib import Path
import subprocess
import sys
import time

from PIL import Image


FOCUS_COLOR = (60, 127, 177)
ACTION_DELAY = 0.65
FRAME_TIMEOUT = 12


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    width: int
    height: int

    @property
    def right(self):
        return self.x + self.width

    @property
    def bottom(self):
        return self.y + self.height


def active_card(image, factor):
    pixels = image.load()
    minimum_width = round(200 * factor)
    for y in range(round(160 * factor), image.height):
        x = 0
        while x < image.width:
            if pixels[x, y] != FOCUS_COLOR:
                x += 1
                continue
            start = x
            while x < image.width and pixels[x, y] == FOCUS_COLOR:
                x += 1
            if x - start < minimum_width:
                continue
            bottom = y
            while bottom < image.height and pixels[start, bottom] == FOCUS_COLOR:
                bottom += 1
            if bottom - y >= round(100 * factor):
                return Box(start, y, x - start, bottom - y)
    raise AssertionError("active MDI card outline not found")


class GtkMdi:
    def __init__(self, process, window, work, scale):
        self.process = process
        self.window = window
        self.work = work
        self.factor = scale / 100

    def pixels(self, logical):
        return round(logical * self.factor)

    def xdo(self, *args):
        subprocess.run(["xdotool", *(str(arg) for arg in args)], check=True, timeout=8)

    def move(self, x, y):
        self.xdo("mousemove", "--window", self.window, x, y)

    def click(self, x, y):
        self.xdo("mousemove", "--window", self.window, x, y, "mousedown", "1", "sleep", "0.12", "mouseup", "1")
        time.sleep(ACTION_DELAY)

    def key(self, *keys):
        self.xdo("key", "--delay", "120", *keys)
        time.sleep(ACTION_DELAY)

    def capture(self, phase):
        assert self.process.poll() is None, f"GTK exited during {phase}"
        path = self.work / f"{phase}.png"
        subprocess.run(["import", "-window", self.window, str(path)], check=True, timeout=8)
        with Image.open(path) as image:
            return image.convert("RGB")

    def box(self, phase):
        return active_card(self.capture(phase), self.factor)

    def wait_image(self, phase, matches):
        deadline = time.monotonic() + FRAME_TIMEOUT
        while True:
            image = self.capture(phase)
            if matches(image):
                return image
            if time.monotonic() >= deadline:
                raise AssertionError(f"GTK did not present {phase}")
            time.sleep(0.10)

    def wait_box(self, phase, expected):
        def matches(image):
            try:
                actual = active_card(image, self.factor)
            except AssertionError:
                return False
            return self.distance(actual, expected) <= 2

        return active_card(self.wait_image(phase, matches), self.factor)

    def mode(self, card, action):
        offsets = {"minimize": 75, "maximize": 47, "restore": 47, "close": 19}
        self.click(card.right - self.pixels(offsets[action]), card.y + self.pixels(15))

    def drag(self, start, end, phase, expected, restore=None):
        self.move(*start)
        self.xdo("mousedown", "1")
        time.sleep(ACTION_DELAY)
        self.move(*end)
        time.sleep(ACTION_DELAY)
        preview = self.wait_box(f"{phase}-preview", expected)
        if restore is not None:
            self.key("Escape")
        self.xdo("mouseup", "1")
        time.sleep(ACTION_DELAY)
        return preview, self.wait_box(f"{phase}-released", restore or expected)

    def copy(self, expected):
        command = ["python3", "-B", "native/check-gui-clipboard.py"]
        with subprocess.Popen([*command, "--own", "MDI clipboard probe"], stdout=subprocess.PIPE) as owner:
            try:
                assert owner.stdout.readline() == b"READY\n"
                self.key("ctrl+a", "ctrl+c")
                deadline = time.monotonic() + FRAME_TIMEOUT
                while True:
                    result = subprocess.check_output([*command, "--read"], text=True, timeout=4)
                    if result == f"{expected}\n":
                        break
                    if time.monotonic() >= deadline:
                        raise AssertionError(("GTK clipboard", result.removesuffix("\n"), expected))
                    time.sleep(0.10)
            finally:
                owner.terminate()
                owner.wait(timeout=5)

    def edit(self, value):
        self.key("ctrl+a")
        self.xdo("type", "--clearmodifiers", "--delay", "30", value)
        time.sleep(ACTION_DELAY)

    def distance(self, actual, expected):
        return max(abs(a - b) for a, b in zip(
            (actual.x, actual.y, actual.width, actual.height),
            (expected.x, expected.y, expected.width, expected.height),
        ))

    def near(self, actual, expected):
        assert self.distance(actual, expected) <= 2, (actual, expected)

    def body_text(self, image, card):
        crop = image.crop((
            card.x + self.pixels(14), card.y + self.pixels(60),
            card.x + self.pixels(109), card.y + self.pixels(119),
        )).convert("L")
        return crop.point(lambda value: 255 if value < 100 else 0).tobytes()

    def same_body_text(self, first, second, card):
        # A focus change can affect anti-aliasing along otherwise fixed glyph edges.
        changed = sum(a != b for a, b in zip(self.body_text(first, card), self.body_text(second, card)))
        return changed <= self.pixels(8)

    def wait_modal(self, phase, opened):
        def matches(image):
            covered = image.getpixel((self.pixels(8), self.pixels(8))) != (240, 240, 240)
            return covered == opened

        self.wait_image(phase, matches)

    def check(self):
        time.sleep(1)
        self.xdo("windowfocus", "--sync", self.window)
        self.move(self.pixels(670), self.pixels(600))
        self.xdo("click", "--repeat", "62", "--delay", "28", "5")
        time.sleep(1)
        east = self.box("initial")
        self.near(east, Box(self.pixels(222), self.pixels(337), self.pixels(310), self.pixels(235)))
        board = Box(east.x - self.pixels(192), east.y - self.pixels(76), self.pixels(620), self.pixels(360))
        opener = (board.x + self.pixels(36), board.y - self.pixels(18))
        north_home = Box(board.x + self.pixels(16), board.y + self.pixels(14), self.pixels(310), self.pixels(235))
        north = north_home
        start = (north.x + self.pixels(80), north.y + self.pixels(14))
        dx = self.pixels(44)
        dy = self.pixels(26)
        expected = Box(north.x + dx, north.y + dy, north.width, north.height)
        _, north = self.drag(start, (start[0] + dx, start[1] + dy), "move", expected)
        self.copy("Проверить поставку")
        self.edit("north draft saved")
        self.copy("north draft saved")

        corner = (north.right - self.pixels(4), north.bottom - self.pixels(4))
        expected = Box(north.x, north.y, north.width + self.pixels(24), north.height + self.pixels(16))
        _, north = self.drag(corner, (corner[0] + self.pixels(24), corner[1] + self.pixels(16)), "resize", expected)
        corner = (north.right - self.pixels(4), north.bottom - self.pixels(4))
        expected = Box(north.x, north.y, board.right - north.x, board.bottom - north.y)
        _, north = self.drag(corner, (board.right + self.pixels(7), board.bottom + self.pixels(7)),
                            "resize-cancel", expected, restore=north)
        corner = (north.right - self.pixels(4), north.bottom - self.pixels(4))
        expected = Box(north.x, north.y, self.pixels(210), self.pixels(130))
        _, north = self.drag(corner, (corner[0] - self.pixels(180), corner[1] - self.pixels(160)), "resize-minimum", expected)

        before_scroll = self.capture("before-card-scroll")
        self.move(north.x + self.pixels(90), north.y + self.pixels(95))
        self.xdo("click", "5")
        self.wait_image("card-scrolled", lambda image: not self.same_body_text(before_scroll, image, north))
        self.click(north.x + self.pixels(69), north.y + self.pixels(94))
        self.move(board.right + self.pixels(7), north.bottom)
        selection_x = north.x + self.pixels(10)
        selection_y = north.y + self.pixels(82)

        def second_record_selected(image):
            return any(
                image.getpixel((selection_x + x, selection_y + y)) == FOCUS_COLOR
                for x in range(-2, 4) for y in range(-2, self.pixels(18))
            )

        scrolled = self.wait_image("selected-after-card-scroll", second_record_selected)

        self.mode(north, "minimize")
        self.wait_box("minimized", east)
        self.copy("Уточнить маршрут")
        self.click(*opener)
        self.wait_box("restored", north)
        self.wait_image("restored-scroll-selection", lambda image: second_record_selected(image) and
                        self.same_body_text(image, scrolled, north))
        self.mode(north, "maximize")
        maximized = self.wait_box("maximized", board)
        self.mode(maximized, "restore")
        self.wait_box("restored-normal", north)
        self.wait_image("restored-normal-scroll-selection", lambda image: second_record_selected(image) and
                        self.same_body_text(image, scrolled, north))

        self.mode(north, "close")
        self.wait_modal("dirty-close", True)
        self.click(east.x + self.pixels(98), east.y + self.pixels(68))
        self.xdo("type", "--clearmodifiers", "blocked-text")
        self.wait_modal("underlying-card-blocked", True)
        self.key("Escape")
        self.wait_modal("continue-editing", False)
        self.copy("north draft saved")
        self.mode(north, "close")
        self.wait_modal("dirty-save", True)
        self.key("Tab", "space")
        self.wait_box("saved-close", east)
        self.copy("Уточнить маршрут")
        self.click(*opener)
        north = self.wait_box("saved-reopen", north_home)
        self.copy("north draft saved")
        self.edit("north draft discarded")
        self.mode(north, "close")
        self.wait_modal("dirty-discard", True)
        self.key("Tab", "Tab", "space")
        self.wait_box("discarded-close", east)
        self.click(*opener)
        north = self.wait_box("discarded-reopen", north_home)
        self.copy("north draft saved")
        self.mode(north, "close")
        self.wait_modal("clean-close", False)
        self.wait_box("closed", east)
        self.key("Escape")


def main():
    program, directory, factor = sys.argv[1:]
    work = Path(directory)
    with (work / "gtk.out").open("wb") as output, (work / "gtk.err").open("wb") as error:
        mode = "--window" if factor == "100" else "--window-150"
        process = subprocess.Popen([program, mode], stdout=output, stderr=error)
        try:
            try:
                window = subprocess.check_output(
                    ["xdotool", "search", "--sync", "--onlyvisible", "--all", "--pid", str(process.pid), "--name", "^Aila UI$"],
                    timeout=15, text=True,
                ).splitlines()
            except subprocess.TimeoutExpired as failure:
                raise AssertionError((process.poll(), (work / "gtk.err").read_text())) from failure
            assert len(window) == 1, window
            GtkMdi(process, window[0], work, int(factor)).check()
            assert process.wait(timeout=8) == 0
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
    print(f"PASS GTK MDI {factor}%: capture, resize, modes, per-card drafts/selection/scroll and dirty close")


if __name__ == "__main__":
    main()
