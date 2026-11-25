"""Chromium checks for the administration UI, using the real native processes."""

import base64
import contextlib
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import websocket

from vpn_admin import admin_server, client_request, prepare_peer, prepare_web
from vpn_probe import TUNNEL, client_namespace, controller, service


class Page:
    def __init__(self, connection):
        self.connection = connection
        self.sequence = 0

    def command(self, method, **params):
        self.sequence += 1
        self.connection.send(json.dumps({"id": self.sequence, "method": method, "params": params}))
        while True:
            reply = json.loads(self.connection.recv())
            if reply.get("id") == self.sequence:
                assert "error" not in reply, (method, reply.get("error"))
                return reply["result"]

    def evaluate(self, expression):
        reply = self.command("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        assert "exceptionDetails" not in reply, "browser evaluation failed"
        return reply["result"].get("value")

    def wait(self, expression):
        deadline = time.monotonic() + 8
        while not self.evaluate(expression):
            assert time.monotonic() < deadline, expression
            time.sleep(0.05)


@contextlib.contextmanager
def chrome(work):
    browser = shutil.which(os.environ.get("VPN_CHROMIUM", "chromium-browser"))
    assert browser, "set VPN_CHROMIUM to a Chromium executable"
    profile = work / "chromium"
    profile.mkdir(mode=0o700)
    args = [
        browser, "--headless", "--no-sandbox", "--disable-dev-shm-usage",
        "--disable-background-networking", "--disable-component-update", "--no-first-run",
        "--window-size=1280,900", "--remote-debugging-port=0",
        f"--user-data-dir={profile}", "about:blank",
    ]
    with (work / "chrome.log").open("wb") as diagnostics:
        with subprocess.Popen(args, stderr=diagnostics, stdout=diagnostics) as process:
            try:
                port_file = profile / "DevToolsActivePort"
                deadline = time.monotonic() + 10
                while not port_file.exists():
                    assert process.poll() is None, "Chromium exited before opening DevTools"
                    assert time.monotonic() < deadline, "Chromium DevTools startup timed out"
                    time.sleep(0.05)
                port = int(port_file.read_text().splitlines()[0])
                with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as listing:
                    listing.request("GET", "/json/list")
                    endpoints = json.loads(listing.getresponse().read())
                url = next(target["webSocketDebuggerUrl"] for target in endpoints if target["type"] == "page")
                connection = websocket.create_connection(url, timeout=5, suppress_origin=True,
                                                         http_no_proxy=["127.0.0.1", "localhost"])
                try:
                    yield Page(connection)
                finally:
                    connection.close()
            finally:
                process.terminate()
                try:
                    process.wait(4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(4)


def sign_in(page, port, secret):
    page.command("Page.navigate", url=f"http://127.0.0.1:{port}/")
    page.wait('document.readyState === "complete" && !!document.querySelector("#login")')
    assert page.evaluate('document.querySelector("#dashboard").hidden')
    page.evaluate(f'document.querySelector("#secret").value = {json.dumps(secret)};'
                  'document.querySelector("#login").requestSubmit()')
    page.wait('!document.querySelector("#dashboard").hidden && document.querySelector("#tunnel").textContent === "Активен"')
    assert page.evaluate('!document.cookie.includes("ailang_session")')


def add_peer(page, peer):
    prefixes = "\n".join(peer["allowed_ips"])
    page.evaluate(f'document.querySelector("#public-key").value = {json.dumps(peer["public_key"])};'
                  f'document.querySelector("#allowed-ips").value = {json.dumps(prefixes)};'
                  'document.querySelector("#peer-form").requestSubmit()')
    page.wait(f'document.querySelector("#peers").textContent.includes({json.dumps(peer["public_key"])})')


def check_browser(work, wg):
    server_public, secret, _ = prepare_web(work, wg)
    with client_namespace() as first_pid, client_namespace() as second_pid, chrome(work) as page:
        first, alice = prepare_peer(work, wg, server_public, first_pid, 1)
        second, bob = prepare_peer(work, wg, server_public, second_pid, 2)
        with controller(work, 0), service(work, TUNNEL, "ailang-wg") as vpn_port, admin_server(work) as port:
            sign_in(page, port, secret)
            add_peer(page, alice)
            client_request(first, TUNNEL, vpn_port, True)
            add_peer(page, bob)
            page.wait('document.querySelectorAll("#peers tr").length === 2')
            client_request(first, TUNNEL, vpn_port, True)
            client_request(second, TUNNEL, vpn_port, True)

            page.evaluate('document.querySelectorAll("#peers tr")[1].querySelector("button").click()')
            page.wait('document.querySelector("#public-key").readOnly')
            updated_prefixes = json.dumps("10.83.0.3/32\n10.83.0.5/32")
            page.evaluate(f'document.querySelector("#allowed-ips").value = {updated_prefixes};'
                          'document.querySelector("#peer-form").requestSubmit()')
            page.wait('document.querySelectorAll("#peers tr")[1]?.textContent.includes("10.83.0.5/32")')
            page.evaluate('document.querySelectorAll("#peers tr")[1].querySelectorAll("button")[1].click()')
            page.wait('document.querySelector("#template").open')
            template = page.evaluate('document.querySelector("#template-text").value')
            assert "10.83.0.3/32" in template and server_public in template
            assert "PrivateKey = <CLIENT_PRIVATE_KEY>" in template
            page.evaluate('document.querySelector("#template button").click()')
            page.wait('!document.querySelector("#template").open')
            page.wait('document.querySelector("#journal").textContent.includes("peer_updated")')

            screenshot_path = os.environ.get("VPN_BROWSER_SCREENSHOT")
            if screenshot_path:
                data = page.command("Page.captureScreenshot", format="png")["data"]
                Path(screenshot_path).write_bytes(base64.b64decode(data))
            page.command("Emulation.setDeviceMetricsOverride", width=390, height=820, deviceScaleFactor=1, mobile=True)
            page.wait("document.documentElement.scrollWidth <= window.innerWidth")
            page.evaluate('document.querySelectorAll("#peers tr")[0].querySelectorAll("button")[2].click()')
            page.wait('document.querySelectorAll("#peers tr").length === 1')
            client_request(first, TUNNEL, vpn_port, False)
            client_request(second, TUNNEL, vpn_port, True)
            page.evaluate('document.querySelector("#logout").click()')
            page.wait('document.querySelector("#dashboard").hidden')

        with controller(work, 0), service(work, TUNNEL, "ailang-wg") as vpn_port, admin_server(work) as port:
            sign_in(page, port, secret)
            page.wait('document.querySelectorAll("#peers tr").length === 1')
            assert page.evaluate('document.querySelector("#peers tr").textContent.includes("10.83.0.3/32")')
            client_request(first, TUNNEL, vpn_port, False)
            client_request(second, TUNNEL, vpn_port, True)
    print("Chromium administration, two actual VPN clients, revocation and service restart verified.")


if __name__ == "__main__":
    _, directory, wireguard = sys.argv[1:]
    check_browser(Path(directory), wireguard)
