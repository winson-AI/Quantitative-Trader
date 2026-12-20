"""Exercise the portable file and service worker without external quote traffic."""

import subprocess
import sys
from datetime import date, timedelta
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "packaging/mobile"


def exercise(browser, url, installed):
    context = browser.new_context(
        viewport={"width": 320, "height": 690}, locale="en-US"
    )
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url)
    el = page.locator
    expect(el("#source")).to_have_text("Simulated")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if installed:
        page.evaluate("navigator.serviceWorker.ready.then(() => true)")
        page.wait_for_function("!!navigator.serviceWorker.controller")
    context.set_offline(True)
    el("#lang").click()
    expect(el("#load")).to_have_text("联网查询")
    el("#period").fill("5")
    el("#save").click()
    page.reload()
    expect(el("#period")).to_have_value("5")
    expect(el("#lang")).to_have_text("EN")
    el("#code").fill("bad")
    el("#load").click()
    expect(el("#message")).to_contain_text("代码格式")
    el("summary").first.click()
    rows = [f"{date(2026, 1, 1) + timedelta(days=i)},{100 + i}" for i in range(30)]
    el("#csv").fill("\n".join(rows + [rows[-1]]))
    el("#import").click()
    expect(el("#name")).to_have_text("DEMO")
    el("#csv").fill("date,close\n" + "\n".join(rows))
    el("#import").click()
    expect(el("#name")).to_have_text("CSV")
    el("#fee").fill("0")
    el("#slip").fill("0")
    expect(el("#net")).to_have_text(f"+{100 * (127 / 106 - 1):.2f}%")
    expect(el("#hold")).to_have_text(f"+{100 * (129 / 127 - 1):.2f}%")
    expect(el("#fills")).to_have_text("2")
    el("#fee").fill("15")
    assert el("#hold").inner_text() != f"+{100 * (129 / 127 - 1):.2f}%"
    el("#side").select_option("short")
    expect(el("#fills")).to_have_text("0")
    el("#rule").select_option("revert")
    expect(el("#fills")).to_have_text("2")
    el("#side").select_option("both")
    el("#rule").select_option("channel")
    expect(el("#fills")).to_have_text("2")
    el("#reset").click()
    expect(el("#name")).to_have_text("DEMO")
    assert not errors, errors
    context.close()


if __name__ == "__main__":
    with TemporaryDirectory() as temp, sync_playwright() as pw:
        out = Path(temp) / "public"
        subprocess.run([sys.executable, APP / "site.py", out], check=True)
        handler = partial(SimpleHTTPRequestHandler, directory=str(out))
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                chrome = pw.chromium.launch(channel="chrome")
                exercise(chrome, (APP / "index.html").as_uri(), False)
                exercise(chrome, f"http://127.0.0.1:{server.server_port}/", True)
                chrome.close()
                print("PASS: Pocket, portable and offline web app")
            finally:
                server.shutdown()
