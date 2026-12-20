"""Live network, two edits and a restore, isolated from the user's rules."""

from browser_live import server
from playwright.sync_api import expect, sync_playwright


def check():
    with server() as url, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1360, "height": 1000})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(45000)
        page.goto(url)
        el = page.locator
        el(".watchItem", has_text="AAPL").click()
        expect(el(".assetName")).to_contain_text("AAPL")
        el('nav [href="#tuning"]').click()
        expect(el(".twoDay")).to_be_visible()
        el(".pairActions button", has_text="立即复验").click()
        expect(el(".reviewLine")).to_contain_text("下次收盘后更新", timeout=50000)
        el("textarea").fill("短均线10日，长均线60日，止损4%")
        el(".submitTune").click()
        expect(el(".pairSummary")).to_contain_text("修正后", timeout=45000)
        for n in (1, 2):
            el(".adoptBar .primary").click()
            el("dialog .primary").click()
            expect(el(".pairActions")).to_contain_text(f"经验库 · {n}")
            expect(el(".twoDay")).to_contain_text("较修正前")
            page.reload()
            el(".pairActions button", has_text="经验库").click()
            expect(el(".memoryList > div")).to_have_count(n)
            if n == 1:
                el(".memoryList button").click()
                expect(el("input[name='stop_loss']")).to_have_value("4")
                el("input[name='stop_loss']").fill("3.5")
                el(".submitTune").click()
                expect(el(".comparison")).to_contain_text(
                    "止损 4 → 3.5%", timeout=45000
                )
            else:
                page.screenshot(path="/tmp/quantflow-library.png")
                page.keyboard.press("Escape")
        page.screenshot(path="/tmp/quantflow-twoday.png")
        el(".activeVersion button").click()
        el("dialog .primary").click()
        expect(el(".activeVersion")).to_contain_text("内置")
        el(".pairActions button", has_text="经验库").click()
        el(".memoryList button").last.click()
        expect(el("input[name='stop_loss']")).to_have_value("4")
        el(".submitTune").click()
        expect(el(".comparison")).to_contain_text("止损 0 → 4%", timeout=45000)
        expect(el(".activeVersion")).to_contain_text("内置")
        for w in [1360, 1024, 745, 390, 350, 320]:
            page.set_viewport_size({"width": w, "height": 850})
            page.wait_for_timeout(150)
            assert page.evaluate("document.documentElement.scrollWidth") <= w, w
        page.set_viewport_size({"width": 1360, "height": 900})
        el('nav [href="#sentinel"]').click()
        expect(el(".sPair")).to_contain_text("480 根分钟线", timeout=30000)
        el(".sResults button", has_text="修改").click()
        page.get_by_label("往返成本", exact=True).fill("2")
        el("dialog .primary").click()
        expect(el(".sPair")).to_contain_text("往返 2 点", timeout=30000)
        el(".sPair select").select_option(index=1)
        expect(el(".sPair")).to_contain_text("往返 1 点")
        el(".sPair").screenshot(path="/tmp/quantflow-minute-review.png")
        assert not errors, errors
        browser.close()
        print(
            "PASS two-day returns, manual check, revisions, saved experience, reload, reset + restore, minute review history and costs"
        )


if __name__ == "__main__":
    check()
