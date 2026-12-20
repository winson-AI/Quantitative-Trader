"""Live submission smoke test. Isolated test database, illustrative CSV, live daily prices."""

from browser_live import server
from playwright.sync_api import expect, sync_playwright

CSV = """timestamp,price,volume,symbol
2026-06-15 09:30:00,100,201,AAPL
2026-06-15 12:30:00,98.2,101,AAPL
2026-06-15 15:59:00,103,182,AAPL
"""


def check():
    with server() as url, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        p = browser.new_page(viewport={"width": 1380, "height": 960})
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.set_default_timeout(15000)
        p.goto(url)
        el = p.locator
        expect(el(".refresh")).to_be_enabled(timeout=60000)
        el(".watchItem", has_text="AAPL").click()
        expect(el(".assetName")).to_contain_text("AAPL")
        el('nav [href="#tuning"]').click()
        expect(el(".tuneEmpty")).to_be_visible()
        p.screenshot(path="/tmp/qt-initial.png", full_page=True)
        el("textarea").fill("止损5%，不要止损")
        el(".submitTune").click()
        expect(el(".errorNote")).to_contain_text("冲突")
        el(".example").click()
        el(".parseRow .btn").click()
        expect(el('[name="fast_days"]')).to_have_value("10")
        el('[name="stop_loss"]').fill("4")
        el(".submitTune").click()
        expect(el(".comparison")).to_contain_text("止损 0 → 4%")
        expect(el(".comparison .graph canvas").first).to_be_visible()
        expect(el(".activeVersion")).to_contain_text("内置")
        p.screenshot(path="/tmp/qt-experience.png", full_page=True)
        el(".adoptBar .primary").click()
        el("dialog .primary").click()
        expect(el(".activeVersion")).to_contain_text("已启用")
        p.reload()
        expect(el(".activeVersion")).to_contain_text("已启用")
        el('nav [href="#board"]').click()
        expect(el(".legend")).to_contain_text("EWMA10")
        expect(el(".insight").first).to_contain_text("个人规则已启用")
        el('nav [href="#backtest"]').click()
        expect(el(".activeRule")).to_contain_text("止损 4%")
        el('nav [href="#reports"]').click()
        el(".marketCard", has_text="美股").click()
        expect(el(".reportRow", has_text="AAPL")).to_contain_text("个人规则")
        el('nav [href="#tuning"]').click()
        el(".activeVersion button").click()
        el("dialog .primary").click()
        expect(el(".activeVersion")).to_contain_text("使用内置")
        el(".modeTabs button", has_text="Tick").click()
        el('input[type="file"]').set_input_files(
            {"name": "ticks.csv", "mimeType": "text/csv", "buffer": CSV.encode()}
        )
        expect(el("textarea")).to_contain_text("100,201")
        el(".submitTune").click()
        expect(el(".comparison")).to_contain_text("止损 0 → 1.8%")
        expect(el(".comparison")).to_contain_text("止盈 0 → 3%")
        el(".adoptBar button").first.click()
        expect(el(".tuningResult select option")).to_have_count(3)
        p.screenshot(path="/tmp/qt-ticks.png", full_page=True)
        for w in [1280, 1070, 950, 850, 750, 390, 350]:
            p.set_viewport_size({"width": w, "height": 820})
            p.wait_for_timeout(280)
            assert p.evaluate("document.documentElement.scrollWidth") <= w, w
            if w == 390:
                p.screenshot(path="/tmp/qt-phone.png", full_page=True)
        assert not errors, errors
        print(
            "PASS: parsed experience, rejected conflict, fresh regression, explicit activation, persistence, chart+backtest+briefing, reset, CSV import, revalidate, responsive layout."
        )
        browser.close()


if __name__ == "__main__":
    check()
