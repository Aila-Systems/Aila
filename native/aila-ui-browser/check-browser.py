#!/usr/bin/env python3
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.request

import websocket

from check_catalog_accessibility import check_narrow_catalog
from check_countries import check_countries
from check_data import check_data
from check_mdi import check_mdi
from check_navigation import check_navigation
from check_popups import check_popups
from check_themes_state import check_theme_state


class DevTools:
    def __init__(self, socket):
        self.socket = socket
        self.next_id = 1
        self.exceptions = []

    def call(self, method, **params):
        request = self.next_id
        self.next_id += 1
        self.socket.send(json.dumps({"id": request, "method": method, "params": params}))
        while True:
            response = json.loads(self.socket.recv())
            if response.get("method") == "Runtime.exceptionThrown":
                self.exceptions.append(response["params"]["exceptionDetails"])
            if response.get("id") != request:
                continue
            if "error" in response:
                raise RuntimeError(f"{method}: {response['error']}")
            return response.get("result", {})

    def mouse(self, kind, x, y, down):
        params = {"type": kind, "x": x, "y": y, "buttons": int(down)}
        if kind != "mouseMoved":
            params.update(button="left", clickCount=1)
        self.call("Input.dispatchMouseEvent", **params)

    def click(self, selector):
        js_selector = json.dumps(selector)
        location = self.evaluate(f"""
            (() => {{ const r = document.querySelector({js_selector}).getBoundingClientRect();
                     return [r.left + r.width / 2, r.top + r.height / 2]; }})()
        """)
        self.mouse("mouseMoved", *location, False)
        self.mouse("mousePressed", *location, True)
        self.mouse("mouseReleased", *location, False)

    def key(self, key, code, number, modifiers=0, character=None):
        params = dict(key=key, code=code, windowsVirtualKeyCode=number, modifiers=modifiers)
        self.call("Input.dispatchKeyEvent", type="rawKeyDown", **params)
        if character is not None:
            self.call("Input.dispatchKeyEvent", type="char", text=character, **params)
        self.call("Input.dispatchKeyEvent", type="keyUp", **params)

    def evaluate(self, expression):
        result = self.call(
            "Runtime.evaluate", expression=expression, returnByValue=True,
        )
        return result["result"].get("value")

    def expect(self, expected, expression="document.querySelector('main')?.dataset.state"):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            state = self.evaluate(expression)
            if state == expected:
                return state
            if self.exceptions:
                raise RuntimeError(self.exceptions[-1])
            time.sleep(0.02)
        raise RuntimeError(f"Expected {expected!r}, observed {state!r}")


def verify_http(url):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url + "drag.wasm", timeout=5) as response:
        assert response.headers.get_content_type() == "application/wasm"
        assert response.read(4) == bytes([0, 97, 115, 109])
    try:
        opener.open(url + "missing", timeout=5)
        raise RuntimeError("Unknown resource returned success")
    except urllib.error.HTTPError as error:
        with error:
            assert error.code == 404


def debug_socket(profile):
    endpoint = profile / "DevToolsActivePort"
    deadline = time.monotonic() + 8
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while time.monotonic() < deadline:
        if endpoint.is_file():
            lines = endpoint.read_text().splitlines()
            if lines and lines[0].isdigit():
                with opener.open(f"http://127.0.0.1:{lines[0]}/json/list", timeout=3) as response:
                    for target in json.load(response):
                        if target["type"] == "page":
                            return websocket.create_connection(
                                target["webSocketDebuggerUrl"], timeout=8, suppress_origin=True, http_proxy_host=None
                            )
        time.sleep(0.03)
    raise RuntimeError("Chromium failed to expose a DevTools page")


def check_drag(page):
    page.expect("2 0 20 20 90 60")
    page.call("Network.emulateNetworkConditions", offline=True,
              latency=0, downloadThroughput=0, uploadThroughput=0)

    page.mouse("mouseMoved", 35, 31, False)
    page.mouse("mousePressed", 35, 31, True)
    page.expect("1 1 20 20 90 60")
    page.mouse("mouseMoved", 60, 48, True)
    page.mouse("mouseMoved", 128, 82, True)
    page.expect("1 1 113 71 90 60")
    page.mouse("mouseReleased", 128, 82, False)
    print(page.expect("1 0 113 71 90 60"))

    page.mouse("mouseMoved", 95, 68, False)
    page.mouse("mousePressed", 95, 68, True)
    page.mouse("mouseMoved", 117, 92, True)
    page.expect("2 2 113 71 112 84")
    page.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape")
    page.call("Input.dispatchKeyEvent", type="keyUp", key="Escape", code="Escape")
    page.mouse("mouseMoved", 190, 150, True)
    page.mouse("mouseReleased", 190, 150, False)
    print(page.expect("2 0 113 71 112 84"))


def check_demo(page):
    page.expect("true", "document.documentElement.dataset.ailaReady")
    active = page.evaluate("""
        (() => { const r = document.querySelector('#run-command').getBoundingClientRect();
                 return [r.left + r.width / 2, r.top + r.height / 2]; })()
    """)
    disabled = page.evaluate("""
        (() => { const r = document.querySelector('#disabled-command').getBoundingClientRect();
                 return [r.left + r.width / 2, r.top + r.height / 2]; })()
    """)
    output = "document.querySelector('#command-result').textContent"
    page.expect("Готово к запуску", output)
    page.call("Network.emulateNetworkConditions", offline=True,
              latency=0, downloadThroughput=0, uploadThroughput=0)
    for location, expected in ((active, "Команда выполнена"), (disabled, "Команда выполнена"),
                               (active, "Готово к запуску")):
        page.mouse("mousePressed", *location, True)
        page.mouse("mouseReleased", *location, False)
        page.expect(expected, output)
    print("PASS Aila UI catalog command, disabled control and offline update")
    check_notification(page)
    check_themes(page)
    check_forms(page)
    check_navigation(page)
    check_popups(page)
    if page.evaluate("document.documentElement.hasAttribute('data-aila-data-module')"):
        check_data(page)
    if page.evaluate("document.documentElement.hasAttribute('data-aila-mdi-module')"):
        check_mdi(page)
        check_theme_state(page)
    if page.evaluate("document.documentElement.hasAttribute('data-aila-countries-module')"):
        check_countries(page)


def check_notification(page):
    result = "document.getElementById('system-result')"
    page.expect("polite", result + ".getAttribute('aria-live')")
    page.expect("Уведомления готовы", result + ".textContent")
    page.evaluate("document.getElementById('notify-system').scrollIntoView({block: 'center'})")
    page.click("#notify-system")
    page.expect("1", result + ".dataset.ailaState")
    page.expect("Уведомление Aila UI", result + ".textContent")
    page.click("#notify-system")
    page.expect("0", result + ".dataset.ailaState")
    page.expect("Уведомления готовы", result + ".textContent")
    page.evaluate("window.scrollTo(0, 0)")
    print("PASS Aila UI notification updates exactly once per offline browser click")


def check_themes(page):
    root_theme = "document.documentElement.dataset.ailaTheme"
    choices = page.evaluate("""
        [...document.querySelectorAll('#theme-picker button')].map(button => button.dataset.ailaThemeId)
    """)
    assert choices == [
        "w7", "w10-light", "w10-dark", "w11-light", "w11-dark",
        "halo-light", "halo-dark", "blue", "gtk4", "kde", "macos",
    ]
    page.evaluate("document.getElementById('draft-a-name').focus()")
    page.call("Input.insertText", text="Тест")
    draft = "document.getElementById('draft-a-name').value"
    focused = "document.activeElement.id"
    text = page.evaluate(draft)
    assert "Тест" in text, text
    states = []
    for theme in [*choices, "w7"]:
        selector = json.dumps(f'[data-aila-theme-id="{theme}"]')
        element = f"document.querySelector({selector})"
        location = page.evaluate(f"""
            (() => {{ const r = {element}.getBoundingClientRect();
                     return [r.left + r.width / 2, r.top + r.height / 2]; }})()
        """)
        page.mouse("mousePressed", *location, True)
        page.mouse("mouseReleased", *location, False)
        page.expect(theme, root_theme)
        page.expect("true", f"{element}.getAttribute('aria-pressed')")
        page.expect(text, draft)
        page.expect("draft-a-name", focused)
        states.append(page.evaluate("""
            (() => {
                const root = getComputedStyle(document.documentElement);
                const header = getComputedStyle(document.querySelector('.header'));
                const button = getComputedStyle(document.querySelector('#theme-picker button'));
                return [root.backgroundColor, root.color, header.backgroundColor, button.borderRadius].join(' ');
            })()
        """))
    assert len(set(states)) == 11 and states[0] == states[-1], states
    print("PASS 11 offline themes, live style refresh and draft/focus round trip")


def check_forms(page):
    a = "document.getElementById('draft-a-name')"
    b = "document.getElementById('draft-b-name')"
    status = "document.getElementById('draft-a-status').textContent"
    page.evaluate(f"{a}.focus()")
    page.key("Tab", "Tab", 9)
    page.expect("draft-a-notes", "document.activeElement.id")
    page.key("Tab", "Tab", 9, modifiers=8)
    page.expect("draft-a-name", "document.activeElement.id")
    page.evaluate(f"{a}.select()")
    page.call("Input.insertText", text="\u3000\u00a0")
    page.click("#draft-a-save")
    page.expect("Укажите название", status)
    page.expect("true", f"{a}.getAttribute('aria-invalid')")
    page.expect("draft-a-name", "document.activeElement.id")

    page.evaluate(f"{a}.select(); window.testComposition = [];")
    for kind in ("compositionstart", "compositionupdate", "compositionend"):
        page.evaluate(f"{a}.addEventListener('{kind}', (event) => testComposition.push(event.type))")
    page.call("Input.imeSetComposition", text="е", selectionStart=1, selectionEnd=1)
    page.expect("е", f"{a}.value")
    page.evaluate("document.getElementById('draft-a').requestSubmit()")
    page.expect("Укажите название", status)
    page.call("Input.insertText", text="ё")
    page.expect("ё", f"{a}.value")
    composition = page.evaluate("testComposition")
    assert composition[0] == "compositionstart" and composition[-1] == "compositionend", composition

    notes = "document.getElementById('draft-a-notes')"
    search = "document.getElementById('draft-a-search')"
    page.evaluate(f"{a}.select()")
    page.expect([0, 1], f"[{a}.selectionStart, {a}.selectionEnd]")
    page.key("c", "KeyC", 67, modifiers=2)
    page.evaluate(f"{notes}.focus()")
    page.key("v", "KeyV", 86, modifiers=2)
    page.expect("ё", f"{notes}.value")
    page.call("Input.insertText", text="\nВторая строка")
    page.expect("ё\nВторая строка", f"{notes}.value")
    page.evaluate(f"{search}.focus()")
    page.call("Input.insertText", text="поиск")
    page.expect("поиск", f"{search}.value")

    radio = "document.getElementById('draft-a-strict')"
    page.evaluate("document.getElementById('draft-a-normal').focus()")
    page.key("ArrowRight", "ArrowRight", 39)
    page.expect(True, f"{radio}.checked")
    slider = "document.getElementById('draft-a-priority')"
    page.evaluate(f"{slider}.focus()")
    page.key("ArrowRight", "ArrowRight", 39)
    page.expect("6", f"{slider}.value")

    box = "document.getElementById('draft-a-notify')"
    page.evaluate(f"{box}.focus()")
    page.key(" ", "Space", 32)
    page.expect(True, f"{box}.checked")
    page.evaluate(f"{a}.focus()")
    page.key("Enter", "Enter", 13, character="\r")
    page.expect("Сохранено", status)
    page.expect("false", f"{a}.getAttribute('aria-invalid')")
    page.evaluate(f"{a}.focus(); {a}.select()")
    page.call("Input.insertText", text="Запад")
    page.click("#draft-a-notify")
    page.click("#draft-a-normal")
    page.evaluate(f"{slider}.focus()")
    page.key("ArrowLeft", "ArrowLeft", 37)
    page.click("#draft-a-cancel")
    page.expect("Изменения отменены", status)
    page.expect("ё", f"{a}.value")
    page.expect("ё\nВторая строка", f"{notes}.value")
    page.expect(True, "document.getElementById('draft-a-notify').checked")
    page.expect(True, f"{radio}.checked")
    page.expect("6", f"{slider}.value")
    page.expect("Восток", f"{b}.value")
    print("PASS Aila browser forms: keyboard, selection, clipboard, IME, Unicode validation, save and cancel")


def run(browser, url, work, demo):
    if not demo:
        verify_http(url)
    profile = work / "profile"
    with (work / "chromium.log").open("wb") as log:
        process = subprocess.Popen(
            [
                browser, "--headless", "--no-proxy-server", "--no-first-run",
                "--disable-background-networking", "--remote-debugging-port=0",
                f"--user-data-dir={profile}", "about:blank",
            ],
            env={**os.environ, "NO_PROXY": "127.0.0.1,localhost"},
            stdout=log,
            stderr=log,
        )
        try:
            with closing(debug_socket(profile)) as socket:
                page = DevTools(socket)
                page.call("Runtime.enable")
                page.call("Page.enable")
                page.call("Network.enable")
                if demo:
                    for factor in (1, 1.5):
                        page.call("Network.emulateNetworkConditions", offline=False,
                                  latency=0, downloadThroughput=-1, uploadThroughput=-1)
                        page.call("Emulation.setDeviceMetricsOverride", width=860, height=900,
                                  deviceScaleFactor=factor, mobile=False)
                        page.call("Page.navigate", url=url)
                        check_demo(page)
                        check_narrow_catalog(page, factor)
                        print(f"PASS catalog at {factor * 100:.0f}%")
                else:
                    page.call("Page.navigate", url=url)
                    check_drag(page)
        finally:
            process.terminate()
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("browser")
    parser.add_argument("url")
    parser.add_argument("work", type=Path)
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    run(args.browser, args.url, args.work, args.demo)


if __name__ == "__main__":
    main()
