"""Refresh, gate signals and archive point-in-time pre-market reports."""

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from . import store
from .catalog import INDICES, MARKETS
from .marketdata import fetch_bars
from .model import model_review
from .sessions import market_clock, prepare_for
from .strategies import STRATEGIES, WARMUP, analyze

log = logging.getLogger(__name__)
sync_lock = threading.Lock()
watch_lock = threading.Lock()


def now_utc():
    return datetime.now(UTC)


def watch():
    return list(store.items("watch").values())


def pull(asset, now):
    """Keep the last good cache if a provider fails or returns conflicting data."""
    symbol = asset["symbol"]
    through = market_clock(asset["market"], now)["last_close_date"]
    if not through:
        raise ValueError("超出交易日历覆盖范围")
    data = fetch_bars(asset, through=through)
    data["bars"] = [b for b in data["bars"] if b["date"] <= through]
    if len(data["bars"]) < 2:
        raise ValueError("已收盘行情不足两条")
    if not data["verified"]:
        raise ValueError(data["verification"])
    prior = store.get("prices", symbol)
    if prior and prior["bars"][-1]["date"] > data["bars"][-1]["date"]:
        raise ValueError("行情源返回了更早的日期")
    data["fetched"] = now_utc().isoformat()
    store.write("prices", symbol, data)
    store.delete("errors", symbol)
    return data


def update(asset, now):
    try:
        pull(asset, now)
    except ValueError as exc:
        log.warning("Update %s: %s", asset["symbol"], exc)
        store.write("errors", asset["symbol"], str(exc)[:140] or "行情校验未通过")
    except Exception:
        log.exception("Unexpected update failure for %s", asset["symbol"])
        store.write("errors", asset["symbol"], "联网校验失败，请稍后刷新")


def refresh(assets, now):
    with ThreadPoolExecutor(max_workers=7) as pool:
        list(pool.map(lambda a: update(a, now), assets))


def quote(asset, now, full=False):
    symbol = asset["symbol"]
    data = store.get("prices", symbol, {})
    bars = data.get("bars", [])
    error = store.get("errors", symbol)
    expected = market_clock(asset["market"], now)["last_close_date"]
    last = bars[-1] if bars else {}
    issue = error or ("" if bars else "等待联网获取数据")
    if not issue and (not expected or last["date"] != expected):
        issue = (
            f"数据截至 {last['date']}，尚未取得 {expected} 收盘数据"
            if expected
            else "交易日历待更新"
        )
    if not issue and not data.get("verified"):
        issue = "数据未通过校验"
    if not issue and len(bars) <= WARMUP:
        issue = f"仅有 {len(bars)} 条日线，策略至少需要 {WARMUP + 1} 条"
    result = dict(
        asset,
        date=last.get("date"),
        close=last.get("close"),
        change=last["close"] - bars[-2]["close"] if len(bars) > 1 else None,
        change_pct=100 * (last["close"] / bars[-2]["close"] - 1)
        if len(bars) > 1
        else None,
        spark=[b["close"] for b in bars[-45:]],
        issue=issue,
        fetched=data.get("fetched"),
        source=data.get("source"),
        verification=data.get("verification"),
        url=data.get("url"),
        expected=expected,
        count=len(bars),
        rules=store.get("rules", symbol, {}),
    )
    if full:
        result["bars"] = bars
    return result


def detail(asset, now, fee=10.0, days=0):
    q = quote(asset, now, full=True)
    q["analyses"] = {}
    q["model"] = None
    if not q["issue"]:
        bars = q["bars"]
        q["analyses"] = {
            s: analyze(
                bars, s, fee, days=days, params=q["rules"].get(s, {}).get("params")
            )
            for s in STRATEGIES
        }
        q["model"] = model_review(q["bars"])
    return q


def _report_entry(asset, now):
    item = detail(asset, now)
    item.pop("bars")
    item.pop("spark")
    for analysis in item["analyses"].values():
        analysis["backtest"].pop("equity")
    return item


def make_report(market, now, mode):
    clock = market_clock(market, now)
    entries = [_report_entry(a, now) for a in watch() if a["market"] == market]
    return {
        "created": now_utc().isoformat(),
        "mode": mode,
        "market": market,
        "session": prepare_for(market, now) or clock["next_open"][:10],
        "through": clock["last_close_date"],
        "entries": entries,
        "calendar_note": clock["calendar_note"],
    }


def _retryable(item):
    # Another download cannot extend a current, verified but too short history.
    return bool(item["issue"]) and (
        item["date"] != item["expected"] or item["count"] > WARMUP
    )


def schedule(now, startup=False):
    """Archive once per session. Only repair missing entries before the bell."""
    if not sync_lock.acquire(False):
        return
    try:
        assets = watch()
        pending, due = [], {}
        for market in MARKETS:
            watched = [a for a in assets if a["market"] == market]
            group = watched + [a for a in INDICES if a["market"] == market]
            if not group:
                continue
            clock = market_clock(market, now)
            if not clock["last_close_date"]:
                continue
            session = prepare_for(market, now)
            key = f"{session}/{market}"
            prior = store.get("reports", key) if watched and session else None
            elapsed = now.timestamp() - store.get("attempt", market, 0)
            deadline = (
                datetime.fromisoformat(clock["next_open"])
                if clock["state"] == "preopen"
                else None
            )
            if watched and session and not prior:
                # First pass, including a single catch-up if the service was asleep.
                targets = group
                due[market] = (key, None, watched, deadline)
            elif prior and deadline:
                if elapsed < 90:
                    continue
                failed = {e["symbol"] for e in prior["entries"] if _retryable(e)}
                targets = [a for a in watched if a["symbol"] in failed]
                if targets:
                    due[market] = (key, prior, targets, deadline)
            elif startup or elapsed >= 900:
                # Outside preparation, repair only the dashboard's live cache.
                targets = [a for a in group if _retryable(quote(a, now))]
            else:
                targets = []
            if targets:
                pending.extend(targets)
                store.write("attempt", market, now.timestamp())
        if pending:
            refresh(pending, now)
        for market, (key, prior, targets, deadline) in due.items():
            if prior:
                # Keep successful entries and their original data timestamps.
                fixes = {a["symbol"]: _report_entry(a, now) for a in targets}
                if now_utc() < deadline:
                    prior["entries"] = [
                        fixes.get(e["symbol"], e) for e in prior["entries"]
                    ]
                    store.write("reports", key, prior)
            else:
                report = make_report(market, now, "catchup")
                if deadline and datetime.fromisoformat(report["created"]) < deadline:
                    report["mode"] = "preopen"
                if report["entries"]:
                    store.write("reports", key, report)
    finally:
        sync_lock.release()


def worker(stop):
    first = True
    while not stop.is_set():
        try:
            schedule(now_utc(), first)
        except Exception:
            log.exception("Scheduler failed")
        first = False
        now = now_utc()
        stop.wait(5 - now.timestamp() % 5)
