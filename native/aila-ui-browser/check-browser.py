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
                page.call("Page.navigate", url=url)
                if demo:
                    check_demo(page)
                else:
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
