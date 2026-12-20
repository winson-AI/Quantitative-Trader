"""Run .venv/bin/python -m tests.verify_sentinel > validation/sentinel-YYYY-MM-DD.md

Read two public Sina endpoints. Exercise the pure replay and checkpoint engines
in memory, without importing the app, accessing its database or sending alerts.
"""

from collections import Counter
from datetime import datetime, timedelta
from math import isclose
from zoneinfo import ZoneInfo

from quant import checkpoints, futures_feed, intraday
from quant.sessions import market_clock

BEIJING = ZoneInfo("Asia/Shanghai")
SYMBOLS = ("IF0", "IH0", "IC0", "IM0", "IF2701")
COST = 1.0


def _paper_day(bars: list[dict]) -> tuple[int, dict]:
    """Treat each traded minute close as one fresh simulated last price.

    Only earlier completed bars in the same session inform the decision. A
    simulated quote is received at its timestamp. No intra-minute interpolation.
    """
    assert len(bars) == 240
    book = {}
    quotes = started = 0
    for session in (bars[:120], bars[120:]):
        prior = []
        for bar in session:
            now = datetime.fromisoformat(bar["time"]).replace(tzinfo=BEIJING)
            book = checkpoints.expire(book, now)
            if bar["volume"]:
                decision = intraday.analyze(prior)
                quote = {"time": bar["time"], "price": bar["close"]}
                before = book["samples"]
                book = checkpoints.advance(book, quote, decision["side"], COST)
                quotes += 1
                if book["samples"] > before:
                    settled = book["recent"][0]
                    assert settled["end"] == settled["due"] == quote["time"]
                    assert settled["exit"] == quote["price"]
                if book["pending"] and book["pending"]["time"] == quote["time"]:
                    assert decision["ready"] and decision["side"] != "flat"
                    started += 1
            prior.append(bar)
        # Exercise the expiry path at the end of both exchange sessions.
        book = checkpoints.expire(book, now + timedelta(seconds=31))
        assert book["pending"] is None
    assert book["samples"] + book["missed"] == started
    return quotes, book


def _stats(result: dict) -> str:
    long, short = result["long"], result["short"]
    for field in ("wins", "samples"):
        assert result[field] == long[field] + short[field]
    assert isclose(result["net"], long["net"] + short["net"], abs_tol=1e-7)
    assert all(0 <= s["wins"] <= s["samples"] for s in (long, short))
    return " | ".join(
        f"{r['wins']}/{r['samples']} | {r['net']:+.1f}" for r in (long, short, result)
    )


def verify():
    now = datetime.now(BEIJING)
    clock = market_clock("CFFEX", now)
    snapshots = futures_feed.fetch_quotes(list(SYMBOLS))
    data, history, paper = [], [], []
    conflicts = []
    negative = history_count = settled_count = missed_count = 0
    for symbol in SYMBOLS:
        quote = snapshots[symbol]
        bars = futures_feed.fetch_minutes(symbol, now)
        first, last = bars[0], bars[-1]
        # The feed enforces distinct, regular-session minute close labels.
        # Exactly 240 such labels cover both 120-minute sessions.
        counts = Counter(b["time"][:10] for b in bars)
        full = [
            d for d, n in counts.items() if n == 240 and d <= clock["last_close_date"]
        ]
        latest = max(full)
        diff = "非同刻"
        if quote["time"] == last["time"]:
            gap = round(quote["price"] - last["close"], 6)
            diff = f"{gap:+.1f}" if gap else "0.0"
            if gap:
                conflicts.append(f"{symbol} 同刻价差为 {diff} 点")
        data.append(
            f"| [{symbol}](https://finance.sina.com.cn/futures/quotes/{symbol}.shtml) "
            f"| {first['time'][:16]} 至 {last['time'][:16]} | {len(bars)} | "
            f"{len(full)}/{len(counts)} | {quote['time']} | {quote['price']:.1f} | "
            f"{last['close']:.1f} | {diff} |"
        )

        replay = intraday.replay(bars, COST)
        assert replay["asof"] == last["time"] and replay["samples"] <= replay["windows"]
        history.append(f"| {symbol} | {replay['windows']} | {_stats(replay)} |")
        negative += int(replay["net"] < 0)
        history_count += replay["samples"]
        quotes, book = _paper_day([b for b in bars if b["time"][:10] == latest])
        settled_count += book["samples"]
        missed_count += book["missed"]
        paper.append(
            f"| {symbol} | {latest} | {quotes} | {_stats(book)} | {book['missed']} |"
        )

    print("# 股指期货哨兵联网核验与离线演练\n")
    state = {"open": "交易中", "closed": "休市", "preopen": "盘前", "break": "午休"}
    print(
        f"北京时间 {now:%Y-%m-%d %H:%M:%S}，中金所股指期货处于{state[clock['state']]}状态。"
        "**本次真实盘中跟踪样本为 0。** 脚本仅读取新浪期货快照与历史分钟线，"
        "全部演练在内存完成，未接入应用数据库、通知或交易账户。\n"
    )
    print("## 同源数据核对\n")
    print(
        "| 合约 | 分钟线起止时间 | 根数 | 完整日/覆盖日 | 快照时间 | 快照价 | 分钟收盘价 | 同刻差值 |"
    )
    print("|---|---|---:|---:|---|---:|---:|---:|")
    print(*data, sep="\n")
    note = "、".join(conflicts) + "，需复核。" if conflicts else "未发现同刻价格冲突。"
    print(
        f"\n差值取快照价减最后一分钟收盘价。{note}"
        "下列两项检验只使用分钟线，保留全部合约以便排查。主连序列可能换月，IF2701 是独立月份合约。\n"
    )
    print("## 全区间五分钟回放\n")
    print(
        "连续 20 根分钟线后每 5 分钟判断一次，按下一分钟开盘至第 5 分钟收盘计点。"
        "遇缺口、午休或隔夜重新预热。窗口数包含观望，进出时无成交的窗口不计入方向样本。"
        "两表均按每次往返扣 1 个指数点，净点大于零才计胜。\n"
    )
    columns = (
        "多头胜数/样本 | 多头净点 | 空头胜数/样本 | 空头净点 | 总胜数/样本 | 总净点"
    )
    print(f"| 合约 | 窗口 | {columns} |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|")
    print(*history, sep="\n")
    print(
        f"\n回放共记录 {history_count} 个方向样本，{negative}/{len(SYMBOLS)} 个合约的总净点为负。\n"
    )
    print("## 最近完整交易日的检查点演练\n")
    print(
        "每 60 秒以当分钟收盘价模拟一笔即时快照。方向仅使用该时刻之前已收盘的同段分钟线。"
        "没有待评记录时才登记方向，5 分钟后用到期报价结算，超过 30 秒宽限期记为漏评。\n"
    )
    print(f"| 合约 | 日期 | 模拟快照 | {columns} | 漏评 |")
    print("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    print(*paper, sep="\n")
    print(
        f"\n演练共结算 {settled_count} 个方向样本，漏评 {missed_count} 个。"
        "未验证盘中 10 秒轮询、行情延迟、盘口过滤、通知送达或实际成交。"
        "两表使用不同的时间区间与取价方式，结果不能直接比较，也不能据此判断未来表现。"
    )


if __name__ == "__main__":
    verify()
