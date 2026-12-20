"""Optional live browser acceptance, run after building web/. Never touch the real watchlist."""

import os
import socket
import subprocess
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def server():
    with tempfile.TemporaryDirectory() as folder:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        url = f"http://127.0.0.1:{port}/"
        p = subprocess.Popen(
            [
                str(ROOT / ".venv/bin/python"),
                "-m",
                "uvicorn",
                "quant.app:app",
                "--port",
                str(port),
                "--no-access-log",
            ],
            cwd=ROOT,
            env={**os.environ, "QUANTFLOW_DB": str(Path(folder) / "quotes.db")},
        )
        try:
            for _ in range(80):
                if p.poll() is not None:
                    raise RuntimeError("Local web service failed")
                try:
                    urllib.request.urlopen(url, timeout=1).close()
                    break
                except OSError:
                    time.sleep(0.15)
            yield url
        finally:
            p.terminate()
            p.wait(timeout=25)


def check():
    with server() as url, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1360, "height": 860})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(30000)
        page.goto(url)
        el = page.locator
        expect(el(".watchItem")).to_have_count(9)
        expect(el(".refresh")).to_be_enabled(timeout=60000)
        expect(el(".verified")).to_contain_text("已校验")
        expect(el(".watchItem .warn")).to_have_count(0)
        expect(el(".mainChart canvas").first).to_be_visible()
        el(".verified").click()
        expect(el("dialog")).to_contain_text("Yahoo Finance")
        page.keyboard.press("Escape")
        el(".ranges button", has_text="半年").click()
        el('[aria-label="收盘走势"]').click()
        el('[aria-label="放大图表"]').click()
        expect(el(".expanded")).to_be_visible()
        page.keyboard.press("Escape")
        el(".aiButton").click()
        el("dialog button", has_text="样本外检验").click()
        expect(el("dialog")).to_contain_text("多数类基准")
        page.keyboard.press("Escape")
        for filter_name, name in [
            ("A股", "贵州茅台"),
            ("基金", "易方达"),
            ("期货", "沪深300"),
        ]:
            el(".filters button", has_text=filter_name).click()
            el(".watchItem", has_text=name).first.click()
            expect(el(".assetName")).to_contain_text(name)
            expect(el(".insight").first).to_contain_text("策略信号")
        el(".plus").click()
        el(".searchBox input").fill("MSFT")
        el("form button.primary").click()
        expect(el(".watchItem")).to_have_count(10)
        expect(el(".assetName")).to_contain_text("MSFT")
        el('[aria-label="管理自选"]').click()
        el(".watchItem", has_text="MSFT").click()
        el("dialog button", has_text="确认移除").click()
        expect(el(".watchItem")).to_have_count(9)
        el('[aria-label="管理自选"]').click()
        el(".watchItem", has_text="AAPL").click()
        expect(el(".assetName")).to_contain_text("AAPL")
        el(".pick select").select_option("breakout")
        el(".insight .textbtn").first.click()
        expect(el(".equity h2")).to_contain_text("通道突破")
        el(".testForm input").fill("23")
        el("[name=days]").select_option("126")
        el(".testForm .primary").click()
        expect(el(".equity .sectionTitle")).to_contain_text("23 bp")
        expect(el(".rule")).to_have_count(3)
        el('nav [href="#reports"]').click()
        el(".marketCard", has_text="美股").click()
        expect(el(".reportRow")).to_have_count(3)
        with page.expect_download() as download:
            el(".reportTitle button").click()
        text = download.value.path().read_text()
        assert "AAPL" in text and "NVDA" in text and "通道突破" in text
        el('nav [href="#research"]').click()
        expect(el(".papers a").first).to_be_visible()
        el('nav [href="#board"]').click()
        el(".refresh").click()
        expect(el(".toast")).to_contain_text("校验通过", timeout=60000)
        for height, width in [(800, 1280), (900, 1000), (844, 390), (720, 350)]:
            page.set_viewport_size({"width": width, "height": height})
            for name in ("board", "backtest", "reports", "research"):
                el('nav [href="#' + name + '"]').click()
                page.wait_for_timeout(420)
                assert page.evaluate("document.documentElement.scrollWidth") <= width, (
                    name,
                    width,
                )
        assert not errors, errors
        print(
            "PASS: live market data, chart, AI, watchlist CRUD, backtest, brief download, arXiv feed and layout at four widths."
        )
        browser.close()


if __name__ == "__main__":
    check()
