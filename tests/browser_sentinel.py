"""Live browser acceptance for the intraday panel. Always use a temporary DB."""

from browser_live import server
from playwright.sync_api import expect, sync_playwright


def check():
    with server() as url, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1360, "height": 954})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(30000)
        page.goto(url)
        el = page.locator
        click = lambda text: page.get_by_role("button", name=text, exact=True).click()
        el('nav [href="#sentinel"]').click()
        expect(el(".sContracts button")).to_have_count(4)
        expect(el(".sChart canvas").first).to_be_visible(timeout=45000)
        expect(el(".sFactorList > div")).to_have_count(5)
        expect(el(".sResults")).to_contain_text("窗口")
        with page.expect_download() as download:
            el(".sExport").click()
        assert "净点数" in download.value.path().read_text(encoding="utf-8-sig")
        page.screenshot(path="/tmp/quant-sentinel.png", full_page=True)
        click("哨兵说明")
        expect(el("dialog")).to_contain_text("漏评")
        page.keyboard.press("Escape")
        click("联网刷新")
        expect(page.get_by_role("button", name="联网刷新")).to_be_enabled()
        el(".sCard", has_text="IH0").click()
        expect(el(".sChart")).to_contain_text("IH0")
        el(".sCard", has_text="IF0").click()
        for price, direction in [("3930", "up"), ("3900", "down")]:
            page.get_by_label("提醒价格").fill(price)
            page.get_by_label("穿越方向").select_option(direction)
            click("设桩")
            expect(el(".sTags")).to_contain_text(price)
        page.reload()
        expect(el(".sTags button")).to_have_count(2)
        el(".sTags button").first.click()
        expect(el(".sTags button")).to_have_count(1)
        el(".sResults .textbtn").click()
        page.get_by_label("往返成本", exact=True).fill("1.50")
        click("联网重算")
        expect(el(".sResults .textbtn")).to_contain_text("1.50", timeout=30000)
        click("暂停监控")
        expect(el(".sState")).to_have_text("已暂停")
        page.reload()
        click("恢复监控")
        expect(el(".sState")).not_to_have_text("已暂停", timeout=30000)
        click("添加合约")
        page.get_by_label("月份合约代码").fill("IF2701")
        click("联网添加")
        expect(el(".sChart h2")).to_contain_text("IF2701", timeout=30000)
        expect(el(".sContracts button")).to_have_count(5)
        click("移除")
        click("确认移除")
        expect(el(".sContracts button")).to_have_count(4)
        for width in [1280, 1081, 1000, 941, 800, 741, 700, 520, 390, 350, 320]:
            page.set_viewport_size({"width": width, "height": 845})
            page.wait_for_timeout(120)
            delta = page.evaluate(
                "document.documentElement.scrollWidth-window.innerWidth"
            )
            assert delta <= 1, (width, delta)
            if width == 390:
                page.screenshot(path="/tmp/quant-sentinel-mobile.png", full_page=True)
        assert not errors, errors
        browser.close()
        print("Sentinel browser checks passed")


if __name__ == "__main__":
    check()
