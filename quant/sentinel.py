"""Read-only intraday monitoring, independent of daily strategies and T−5 tasks."""

import csv
import io
import logging
import platform
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from . import (
    checkpoints,
    feed_router,
    futures_feed,
    ih_night,
    intraday,
    reconcile,
    regime_service,
    resonance_live,
    risk,
    sentinel_learning,
    sentinel_review,
    signal_fit,
    store,
    swing,
    swing_live,
    twoday,
)
from .sessions import market_clock

router = APIRouter(prefix="/api/sentinel")
ZONE = ZoneInfo("Asia/Shanghai")
INTERVAL = 10
NAMES = {"IF": "沪深300", "IH": "上证50", "IC": "中证500", "IM": "中证1000"}
MAIN = tuple(s + "0" for s in NAMES)
lock = threading.Lock()
log = logging.getLogger(__name__)


def now_local():
    return datetime.now(ZONE)


def timestamp(dt):
    return dt.astimezone(ZONE).strftime("%Y-%m-%d %H:%M:%S")


def parse(stamp):
    return datetime.fromisoformat(stamp).replace(tzinfo=ZONE)


def session_end(dt):
    return (
        dt.replace(hour=11, minute=30, second=0, microsecond=0)
        if dt.hour < 12
        else dt.replace(hour=15, minute=0, second=0, microsecond=0)
    )


def empty(symbol):
    return {
        "symbol": symbol,
        "name": NAMES[symbol[:2]],
        "quote": None,
        "bars": [],
        "analysis": None,
        "replay": None,
        "cost": 1.0,
        "levels": [],
        "anchor": None,
        "book": checkpoints.expire({}, now_local()),
        "cooldown": {},
        "problem": "",
        "minute_problem": "",
        "last_poll": None,
        "last_minute": None,
        "limited": False,
    }


def read():
    state = store.get("sentinel", "current")
    if state is not None:
        return state
    return {
        "enabled": True,
        "notify": False,
        "events": [],
        "last_scan": None,
        "contracts": {s: empty(s) for s in MAIN},
        "phase": None,
        "notice_error": "",
    }


def _review_error(item, bars, now):
    issue = item["minute_problem"] or item["problem"]
    if issue:
        return issue
    through = market_clock("CFFEX", now)["last_close_date"]
    if through and (not item["quote"] or item["quote"]["time"] < through + " 15:00:00"):
        return "尚未取得最近收盘的有效快照"
    # A new trading day's ticker must not erase a known discrepancy in
    # yesterday's closing print while that close is still part of the pair.
    dates = twoday.sessions("CFFEX", through)
    for bar in bars:
        if bar["time"][:10] in dates:
            price = item.get("closes", {}).get(bar["time"])
            if price is not None and abs(price - bar["close"]) > 1e-6:
                return f"{bar['time'][:10]} 同刻价格不一致，快照 {price:.1f} / 分钟线 {bar['close']:.1f}"
    return ""


def save(state):
    journal = state.pop("_journal", [])
    reviews = state.pop("_reviews", {})
    first = state.pop("_notify_since", False)
    if first is not False:
        send_new(state, first)
    store.write_many([("sentinel", "current", state), *journal])
    # Settle at the close before taking the two-session journal snapshot.
    for symbol, (bars, manual) in reviews.items():
        item = state["contracts"][symbol]
        now = now_local()
        audit = item.get("audit", {})
        issue = audit.get("error", "")
        if not issue and not audit.get("days"):
            issue = _review_error(item, bars, now) or "缺少跨源核验记录"
        sentinel_review.refresh(
            symbol,
            bars,
            item["cost"],
            now,
            force=manual,
            problem=issue,
            validation=audit.get("days"),
        )


def record(state, item, previous, now):
    """Write a call at issue time, then update that same row on resolution."""
    book = item["book"]
    prior = previous["pending"]
    pending = book["pending"]
    if prior and pending and prior["time"] == pending["time"]:
        return
    area = "sentinel_calls/" + item["symbol"]
    journal = state.setdefault("_journal", [])
    if prior:
        missed = book["missed"] > previous["missed"]
        result = dict(prior) if missed else dict(book["recent"][0])
        result.update(status="漏评" if missed else "已复核", checked=timestamp(now))
        journal.append((area, prior["time"], result))
    if pending:
        if (policy := item.get("_policy")) and policy["id"]:
            pending.update(
                experiment=policy["id"],
                matched=signal_fit.matches(policy["rule"], item["analysis"]),
            )
        pending.update(
            issued=timestamp(now),
            score=item["analysis"]["score"],
            bar_time=item["bars"][-1]["time"],
            observation=observe(item, pending["side"]),
        )
        journal.append((area, pending["time"], dict(pending, status="待复核")))


def alarm(state, item, now, kind, message, key="", delay=120):
    if key:
        prior = item["cooldown"].get(key)
        if prior and (now - parse(prior)).total_seconds() < delay:
            return
        item["cooldown"][key] = timestamp(now)
    state["events"].insert(
        0,
        {
            "time": timestamp(now),
            "symbol": item["symbol"],
            "kind": kind,
            "text": message,
        },
    )
    del state["events"][150:]


def notify_local(message):
    # Only fixed AppleScript source. Notifications use this Mac, no remote relay.
    code = 'on run argv\n display notification (item 1 of argv) with title "QuantFlow · 期货哨兵"\nend run'
    subprocess.run(
        ["/usr/bin/osascript", "-e", code, "--", message],
        timeout=3,
        capture_output=True,
        check=True,
    )


def send_new(state, first):
    if not state["notify"]:
        return
    lines = []
    for event in state["events"]:
        if event is first:
            break
        lines.append(event["symbol"] + " " + event["text"])
    if lines:
        try:
            notify_local(
                " · ".join(lines[:3])
                + (f" 等 {len(lines)} 条" if len(lines) > 3 else "")
            )
            state["notice_error"] = ""
        except (OSError, subprocess.SubprocessError):
            state["notice_error"] = "系统通知未送达，请检查本机通知权限"


def quote_error(item, now):
    q = item["quote"]
    if item["problem"] or not q:
        return item["problem"] or "等待首笔行情"
    dt = parse(q["time"])
    if not 0 <= (now - dt).total_seconds() <= 25 or session_end(dt) != session_end(now):
        return "快照延迟超过 25 秒或时间异常"
    if not item["last_poll"] or (now - parse(item["last_poll"])).total_seconds() > 25:
        return "扫描中断"
    return ""


def conflict(item):
    q = item["quote"]
    bar = item["bars"][-1] if item["bars"] else None
    if q and bar and q["time"] == bar["time"] and abs(q["price"] - bar["close"]) > 1e-6:
        return f"同刻价格不一致，快照 {q['price']:.1f} / 分钟线 {bar['close']:.1f}"
    return ""


def gate(item, now, clock, enabled):
    """Compute on read too, so a stalled worker cannot keep a live label."""
    q, bars, a = item["quote"], item["bars"], item["analysis"]
    if not enabled:
        return "off", "已暂停"
    if clock["state"] != "open":
        return "idle", {
            "closed": "休市待命",
            "break": "午休待命",
            "preopen": "盘前准备",
        }[clock["state"]]
    issue = quote_error(item, now) or conflict(item) or item["minute_problem"]
    if issue:
        return "risk", issue
    if not q["bid"] or not q["ask"]:
        return "risk", "盘口缺少对手报价"
    if q["ask"] - q["bid"] > 2.00001:
        return "risk", "买卖价差超过 2 点"
    end = session_end(now)
    if now + timedelta(minutes=5) > end:
        return "ending", "距休盘不足 5 分钟，仅跟踪已有预测"
    if not bars or session_end(parse(bars[-1]["time"])) != end:
        opening = end - timedelta(hours=2)
        if now - opening < timedelta(seconds=90):
            return "warm", "等待本时段首根分钟线"
        return "risk", "缺少当前时段分钟线"
    bar = bars[-1]
    if q["time"] < bar["time"] or (now - parse(bar["time"])).total_seconds() > 90:
        return "risk", "分钟线超时或领先于快照"
    if not bar["volume"]:
        return "risk", "最近一分钟没有成交"
    if not a or not a["ready"]:
        return "warm", "等待连续 20 根有效分钟线"
    return "live", a["reason"]


def observe(item, side):
    if item["limited"]:
        return "近期在线净点数非正，暂停多空提示，继续跟踪"
    if reason := sentinel_learning.restriction(item, side):
        return reason
    if side in ("long", "short") and item["replay"]:
        stats = item["replay"][side]
        if stats["samples"] >= 20 and stats["net"] <= 0:
            return "该方向近期回放净点数非正，仅记录候选预测"
    return ""


def _engine(item):
    return ih_night if item["symbol"] == "IH0" else swing


def _positions(item):
    for name in ("swing_pending", "ih_pending"):
        yield from item.get(name, {}).values()


def _observe_swing(state, item, now, clock, mode, valid):
    engine = _engine(item)
    # Drain any pre-upgrade month without opening another legacy IH position.
    if engine is ih_night and item.get("swing_pending"):
        swing_live.evaluate(state, item, now, clock, "off", valid)
    return swing_live.evaluate(state, item, now, clock, mode, valid, engine)


def evaluate(state, item, now, clock):
    """Deduplicate crossings and adjudicate one live five-minute call at a time."""
    enabled = state["enabled"]
    mode, reason = gate(item, now, clock, enabled)
    q = item["quote"]
    valid = enabled and not quote_error(item, now) and not conflict(item)
    is_open = clock["state"] == "open"
    # Only an exact end-of-session print may settle at the closing boundary.
    ending = valid and q["time"] == timestamp(session_end(now)) and not is_open
    prior = item["anchor"]
    item["anchor"] = None
    if valid and is_open:
        if (
            prior
            and 0 < (parse(q["time"]) - parse(prior["time"])).total_seconds() <= 35
            and session_end(parse(prior["time"])) == session_end(now)
        ):
            # Freeze automatic thresholds at the previous sample, so that a
            # moving level cannot cross a stationary quote.
            for hit in checkpoints.crossings(
                prior["price"], q["price"], prior["levels"]
            ):
                up = hit["direction"] == "up"
                name = hit["name"]
                label = (
                    name
                    if name.startswith("自设价位")
                    else f"{name} {hit['price']:.1f}"
                )
                alarm(
                    state,
                    item,
                    now,
                    hit["direction"],
                    f"{q['price']:.1f} {'上穿' if up else '下穿'}{label}",
                    f"{name}/{hit['direction']}",
                    90,
                )
        levels = list(item["levels"])
        if mode == "live":
            for alert in item["analysis"].get("alerts", []):
                alarm(state, item, now, "anomaly", alert["text"], alert["key"], 300)
            levels += [
                {"name": l["name"], "price": l["price"], "direction": "both"}
                for l in item["analysis"]["levels"]
            ]
        item["anchor"] = {"time": q["time"], "price": q["price"], "levels": levels}
    if mode == "risk" and reason != item.get("last_risk"):
        alarm(state, item, now, "risk", reason + "，暂停方向提示", "risk", 300)
    item["last_risk"] = reason if mode == "risk" else ""
    previous = book = item["book"]
    side = item["analysis"]["side"] if mode == "live" else "flat"
    if side != "flat" and item["symbol"] in MAIN:
        item["_policy"] = sentinel_learning.policy(
            sentinel_learning.summary(item["symbol"], item["cost"], clock), clock
        )
    before = book.get("missed", 0)
    # No late fill after an outage, even if the packet's exchange timestamp
    # is within the evaluation window.
    book = checkpoints.expire(book, now)
    if valid and (is_open or ending):
        book = checkpoints.advance(book, q, side, item["cost"])
    item["book"] = book
    if book["missed"] > before:
        alarm(state, item, now, "risk", "到期未得到有效报价，记为漏评")
    recent = book["recent"][:20]
    limited = len(recent) >= 10 and round(sum(t["net"] for t in recent), 8) <= 0
    if limited and not item["limited"]:
        alarm(state, item, now, "risk", "原始对照近期在线净点数非正，继续记录样本")
    elif item["limited"] and not limited:
        alarm(state, item, now, "info", "原始对照近期在线净点数转正，仅供复盘")
    item["limited"] = limited
    record(state, item, previous, now)
    item.pop("_policy", None)
    # Historical controls cannot authorize a direction alert.
    try:
        regime_service.evaluate(
            state, item, now, clock, mode, valid and (is_open or ending)
        )
    except Exception:
        log.exception("Five-minute control unavailable for %s", item["symbol"])
    try:
        resonance_live.evaluate(
            state, item, now, clock, mode, valid and (is_open or ending)
        )
    except Exception:
        log.exception("Multi-horizon assessment unavailable for %s", item["symbol"])
    try:
        resonance_live.evaluate(
            state, item, now, clock, mode, valid and (is_open or ending), risk
        )
    except Exception:
        log.exception("Risk assessment unavailable for %s", item["symbol"])
    try:
        signal = _observe_swing(
            state, item, now, clock, mode, valid and (is_open or ending)
        )
    except Exception:
        log.exception("Swing assessment unavailable for %s", item["symbol"])
        signal = None
    if signal:
        direction, text = signal
        alarm(
            state,
            item,
            now,
            direction,
            f"{text} · {q['price']:.1f}",
            direction,
            90,
        )


def _metrics(bars, cost):
    return {
        "bars": [b for b in bars[-240:] if b["time"][:10] == bars[-1]["time"][:10]],
        "replay": intraday.replay(bars, cost),
        "analysis": intraday.analyze(bars),
        "minute_problem": "",
    }


def minutes(symbol, start, cost):
    try:
        bars = futures_feed.fetch_minutes(symbol, start)
        if not bars:
            raise ValueError("暂无完整分钟线")
        return {"_fresh": bars, **_metrics(bars, cost)}
    except ValueError as exc:
        return {"minute_problem": str(exc)}
    except Exception:
        log.exception("Failed to update %s minutes", symbol)
        return {"minute_problem": "分钟分析失败"}


def phase(clock):
    return clock["local_date"] + "/" + clock["state"]


def _verify(state, fresh, quotes, requests, start):
    """Cross-check closed days before the normal evaluation/commit path."""
    contracts = state["contracts"]
    cutoff = market_clock("CFFEX", start)["last_close_date"]
    dates = twoday.sessions("CFFEX", cutoff)
    jobs = {s: fresh.get(s, []) for s in requests}
    known = {
        s: {
            d["day"]: d["contract"]
            for d in contracts[s].get("audit", {}).get("days", [])
        }
        for s in jobs
    }
    results = reconcile.safe(reconcile.check, jobs, quotes, dates, start, known)
    for symbol, manual in requests.items():
        it = contracts[symbol]
        result = results.get(symbol) or {"error": "未获得完整交叉核验结果"}
        old = it.get("audit", {})
        stamp = timestamp(now_local())
        it["retry_review"] = start.timestamp() + 900
        if result["error"]:
            it["audit"] = {**old, "checked": stamp, "error": result["error"]}
            if old.get("error") != result["error"]:
                alarm(
                    state,
                    it,
                    start,
                    "risk",
                    result["error"] + "，保留上次回归",
                    "audit",
                    300,
                )
            state.setdefault("_reviews", {})[symbol] = ([], manual)
            continue
        days = result["days"]
        it["audit"] = {"checked": stamp, "error": "", "days": days}
        for entry in days:
            it.setdefault("closes", {})[entry["day"] + " 15:00:00"] = entry["close"]
        final = days[-1]
        stamp_end = final["day"] + " 15:00:00"
        candidate = result["quote"]
        q = quotes.get(symbol)
        if candidate and (not q or q["time"] <= stamp_end):
            quotes[symbol] = candidate
        # The verified 480 bars are the complete regression input. Keep older
        # intraday history and today's partial bars outside this pair unchanged.
        prior = fresh.get(symbol, [])
        merged = (
            [b for b in prior if b["time"][:10] < dates[0]]
            + result["bars"]
            + [b for b in prior if b["time"][:10] > dates[1]]
        )
        fresh[symbol] = merged
        it.update(_metrics(merged, it["cost"]))
        if merged[-1]["time"] == stamp_end:
            it["minute_source"] = final["selected"]
        if old.get("error") or old.get("days") != days:
            label = "、".join(sorted({d["selected"] for d in days}))
            alarm(
                state,
                it,
                start,
                "info",
                f"{final['contract']} 两日跨源校验通过，采用{label}分钟线",
            )
        state.setdefault("_reviews", {})[symbol] = (result["bars"], manual)


def scan(state, force=False, manual=False, cost_symbol=None):
    start = now_local()
    first = state["events"][0] if state["events"] else None
    contracts = state["contracts"]
    opened = market_clock("CFFEX", start)
    boundary = state["phase"] != phase(opened)
    fresh, checks, previous = {}, {}, {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        requests = {
            s: pool.submit(minutes, s, start, it["cost"])
            for s, it in contracts.items()
            if force
            or s == cost_symbol
            or boundary
            or not it["last_minute"]
            or it["last_minute"][:16] != timestamp(start)[:16]
            or (
                (
                    it["minute_problem"]
                    or (
                        it["bars"]
                        and (start - parse(it["bars"][-1]["time"])).total_seconds() > 85
                    )
                )
                and (start - parse(it["last_minute"])).total_seconds() >= 25
                and opened["state"] == "open"
            )
        }
        for s, job in requests.items():
            it = contracts[s]
            data = job.result()
            fresh[s] = data.pop("_fresh", [])
            previous[s] = {
                k: it.get(k) for k in ("bars", "minute_source", "replay", "analysis")
            }
            it.update(data)
            it["minute_source"] = "新浪" if fresh[s] else None
            it["last_minute"] = timestamp(start)
            audit = it.get("audit", {})
            if (
                manual
                or s == cost_symbol
                or (
                    opened["state"] in ("closed", "preopen")
                    and (force or boundary)
                    and audit.get("days")
                    and audit["days"][-1]["day"] == opened["last_close_date"]
                )
                or (
                    (
                        force
                        or boundary
                        or start.timestamp() >= it.get("retry_review", 0)
                    )
                    and (
                        not audit.get("days")
                        or audit.get("error")
                        or sentinel_review.needs_update(s, it["cost"], start)
                    )
                )
            ):
                checks[s] = manual or s == cost_symbol
    symbols = (
        feed_router.query_symbols(contracts, start)
        if opened["state"] == "open"
        else list(contracts)
    )
    quotes = reconcile.safe(futures_feed.fetch_quotes, symbols)
    # A conflict at a close on the intervening day must not wait for day two.
    for s, bars in fresh.items():
        q = quotes.get(s)
        if (
            bars
            and q
            and q["time"].endswith("15:00:00")
            and q["time"] == bars[-1]["time"]
            and q["price"] != bars[-1]["close"]
        ):
            checks[s] = True
    # Do not hold up expiring predictions while waiting for post-close files.
    draining = opened["state"] != "open" and any(
        it["book"]["pending"]
        or it.get("regime_pending")
        or it.get("multi_pending")
        or it.get("risk_pending")
        for it in contracts.values()
    )
    deferred = bool(checks and draining and not manual and not cost_symbol)
    if checks and not deferred:
        _verify(state, fresh, quotes, checks, start)
        for s in checks:
            it = contracts[s]
            if (
                it.get("audit", {}).get("error")
                and it["audit"].get("days")
                and opened["state"] in ("closed", "preopen")
                and previous[s]["bars"]
            ):
                it.update(previous[s])
    if opened["state"] == "open":
        # A prior month's overnight position may still be open on a roll.
        # Route the actual month independently, without adding it to the watchlist.
        routing = dict(contracts)
        for it in contracts.values():
            for p in _positions(it):
                routing.setdefault(p["contract"], {"quote": None})
        quotes = feed_router.route(routing, quotes, now_local(), fresh)
        for s, bars in fresh.items():
            if bars and contracts[s]["minute_source"] == "天勤":
                contracts[s].update(_metrics(bars, contracts[s]["cost"]))
    now = now_local()
    clock = market_clock("CFFEX", now)
    for symbol, it in contracts.items():
        q = quotes.get(symbol)
        prior = it["quote"]
        it["problem"] = ""
        it["last_poll"] = timestamp(now)
        if not q:
            it["problem"] = it.get("route_issue") or "快照连接失败或数据无效"
        elif q["time"] > timestamp(now) or (prior and prior["time"] > q["time"]):
            it["problem"] = "报价时间异常或倒退"
        else:
            q.setdefault("provider", "新浪")
            if prior and prior.get("provider", "新浪") != q["provider"]:
                it["anchor"] = None
                alarm(
                    state, it, now, "info", f"快照切换至{q['provider']}", "switch", 90
                )
            it["quote"] = q
            if q["time"].endswith("15:00:00"):
                closes = it.setdefault("closes", {})
                closes[q["time"]] = q["price"]
                if len(closes) > 3:
                    del closes[min(closes)]
        it["_dated"] = {
            p["contract"]: quotes.get(p["contract"]) for p in _positions(it)
        }
        evaluate(state, it, now, clock)
        it.pop("_dated", None)
    if deferred:
        if any(
            it["book"]["pending"]
            or it.get("regime_pending")
            or it.get("multi_pending")
            or it.get("risk_pending")
            for it in contracts.values()
        ):
            state["verify_after_close"] = True
        else:
            state.pop("verify_after_close", None)
            _verify(state, fresh, quotes, checks, start)
    state.update(phase=phase(opened), last_scan=timestamp(now))
    state["_notify_since"] = first


def tick(startup=False):
    if not lock.acquire(False):
        return
    try:
        state = read()
        now = now_local()
        clock = market_clock("CFFEX", now)
        active = clock["state"] == "open"
        closing = timedelta(0) <= now - session_end(now) < timedelta(seconds=30)
        pending = [
            i
            for i in state["contracts"].values()
            if i["book"]["pending"]
            or i.get("regime_pending")
            or i.get("multi_pending")
            or i.get("risk_pending")
        ]
        after_close = (
            15 <= now.hour < 19 and clock["last_close_date"] == clock["local_date"]
        )
        retry = (
            state["enabled"]
            and clock["state"] == "closed"
            and any(
                (
                    after_close
                    or it["problem"]
                    or it["minute_problem"]
                    or it.get("audit", {}).get("error")
                )
                and now.timestamp() >= it.get("retry_review", 0)
                and sentinel_review.needs_update(s, it["cost"], now)
                for s, it in state["contracts"].items()
            )
        )
        catchup = state.get("verify_after_close") and not pending
        if state["enabled"] and (
            startup
            or catchup
            or active
            or retry
            or state["phase"] != phase(clock)
            or (closing and pending)
        ):
            if catchup:
                state.pop("verify_after_close", None)
            scan(state, force=startup or closing or catchup)
            save(state)
        elif pending:
            for it in pending:
                evaluate(state, it, now, clock)
            save(state)
        elif not state["enabled"] and any(
            any(_positions(i)) for i in state["contracts"].values()
        ):
            for it in state["contracts"].values():
                _observe_swing(state, it, now, clock, "off", False)
            save(state)
    finally:
        lock.release()


def worker(stop):
    first = True
    while not stop.is_set():
        try:
            tick(first)
        except Exception:
            log.exception("Sentinel scan failed")
        first = False
        # Align to :03, :13, ... to allow a short minute publication lag.
        stop.wait(INTERVAL - (now_local().timestamp() - 3) % INTERVAL)


def view(state, syncing=False):
    now = now_local()
    clock = market_clock("CFFEX", now)
    rows = []
    for item in state["contracts"].values():
        learning = sentinel_learning.summary(item["symbol"], item["cost"], clock)
        item = {**item, "_policy": sentinel_learning.policy(learning, clock)}
        q = item["quote"]
        mode, reason = gate(item, now, clock, state["enabled"])
        regime = regime_service.summary(item, clock, mode)
        if regime:
            regime["signal"] = "flat"
            for result in regime["forward"].values():
                result["active"] = False
        multi = resonance_live.summary(item, clock, mode)
        if multi:
            multi["signal"] = "flat"
            for result in multi["forward"].values():
                result["active"] = False
        prior_risk = resonance_live.summary(item, clock, mode, risk)
        if prior_risk:
            prior_risk["signal"] = "flat"
            for result in prior_risk["forward"].values():
                result["active"] = False
        legacy = swing_live.summary(item, clock, mode)
        current = legacy
        if _engine(item) is ih_night:
            legacy["signal"] = "flat"
            legacy["reason"] = "三年波段仅作对照，IH0 由五年隔夜检验决定"
            for result in legacy["forward"].values():
                result["active"] = False
            current = swing_live.summary(item, clock, mode, ih_night)
        issue = item["problem"] or item["minute_problem"] or conflict(item)
        if mode == "idle" and item.get("audit", {}).get("error"):
            issue = issue or item["audit"]["error"]
        if mode == "idle" and q and not issue:
            expected = (
                clock["local_date"] + " 11:30:00"
                if clock["state"] == "break"
                else clock["last_close_date"] + " 15:00:00"
            )
            if not item["bars"] or min(q["time"], item["bars"][-1]["time"]) < expected:
                issue = "行情未更新至最近休盘时间"
        side = control_side = None
        if mode == "live":
            reason = current["reason"] if current else "指定月份合约仅作对照研究"
            if observe(item, item["analysis"]["side"]):
                mode = "observe"
            else:
                control_side = item["analysis"]["side"]
            if current and current["signal"] in ("long", "short") and not issue:
                side = current["signal"]
                mode = "live"
        rows.append(
            {
                k: v
                for k, v in item.items()
                if k
                not in (
                    "anchor",
                    "cooldown",
                    "last_side",
                    "last_risk",
                    "_policy",
                    "regime_last",
                    "regime_pending",
                    "multi_pending",
                    "multi_last",
                    "risk_last",
                    "risk_pending",
                    "risk_books",
                    "swing_pending",
                    "swing_last",
                    "swing_books",
                    "ih_books",
                    "ih_pending",
                    "ih_last",
                )
            }
            | {
                "mode": mode,
                "reason": reason,
                "side": side,
                "control_side": control_side,
                "issue": issue,
                "review": sentinel_review.summary(item["symbol"]),
                "learning": learning,
                "regime": regime,
                "multi": multi,
                "risk": prior_risk,
                "swing": legacy,
                "ihNight": current if _engine(item) is ih_night else None,
                "age": int((now - parse(q["time"])).total_seconds()) if q else None,
            }
        )
    return {
        "enabled": state["enabled"],
        "notify": state["notify"],
        "notice_error": state["notice_error"],
        "desktop": platform.system() == "Darwin",
        "contracts": rows,
        "events": state["events"],
        "last_scan": state["last_scan"],
        "clock": clock,
        "now": timestamp(now),
        "interval": INTERVAL,
        "syncing": syncing,
    }


@router.get("")
def status():
    return view(read(), lock.locked())


@router.get("/journal/{symbol}")
def export(symbol: str):
    if symbol not in read()["contracts"]:
        raise HTTPException(404, "合约未在监控中")
    rows = store.items("sentinel_calls/" + symbol)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "合约",
            "登记时间",
            "分钟线时间",
            "快照时间",
            "方向",
            "得分",
            "起始价",
            "往返成本",
            "观察原因",
            "到期时间",
            "状态",
            "复核时间",
            "到期快照时间",
            "到期价",
            "净点数",
        ]
    )
    for row in rows.values():
        writer.writerow(
            [
                symbol,
                row["issued"],
                row["bar_time"],
                row["time"],
                "偏多" if row["side"] == "long" else "偏空",
                row["score"],
                row["price"],
                row["cost"],
                row["observation"],
                row["due"],
                row["status"],
                row.get("checked"),
                row.get("end"),
                row.get("exit"),
                row.get("net"),
            ]
        )
    return Response(
        output.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="QuantFlow-{symbol}.csv"'
        },
    )


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    op: Literal[
        "refresh",
        "enable",
        "disable",
        "notifications",
        "add",
        "remove",
        "pin",
        "unpin",
        "cost",
    ]
    symbol: str = Field(
        default="", max_length=6, pattern=r"^I[FHCM](?:0|[0-9]{2}(?:0[1-9]|1[0-2]))$"
    )
    price: float | None = Field(None, gt=0, le=1000000, strict=True)
    direction: Literal["up", "down", "both"] = "both"
    cost: float | None = Field(None, ge=0, le=100, strict=True)
    notify: bool | None = Field(None, strict=True)


def configure(state, command):
    op, s = command.op, command.symbol
    items = state["contracts"]
    if op in ("enable", "disable", "refresh"):
        if op != "refresh":
            state["enabled"] = op == "enable"
            for item in items.values():
                item.update(anchor=None, last_side="flat")
        if op != "disable":
            scan(state, force=True, manual=op == "refresh")
    elif op == "notifications":
        if command.notify is None or platform.system() != "Darwin":
            raise HTTPException(400, "系统通知仅支持 macOS")
        if command.notify:
            try:
                notify_local("已开启本机提醒。请允许脚本编辑器或 osascript 显示通知。")
            except (OSError, subprocess.SubprocessError):
                raise HTTPException(400, "无法发送本机通知，请检查系统设置") from None
        state.update(notify=command.notify, notice_error="")
    elif op == "add":
        if len(s) != 6 or s in items or len(items) >= 8:
            raise HTTPException(400, "请填写未监控的合约月份代码，最多添加 4 个")
        if s[2:] < now_local().strftime("%y%m"):
            raise HTTPException(400, "该合约月份已过")
        items[s] = empty(s)
        prior = store.get("sentinel_archive", s)
        if prior:
            items[s].update(prior)
        scan(state, force=True)
        item = items[s]
        if (
            item["problem"]
            or item["minute_problem"]
            or not item["bars"]
            or not item["quote"]
        ):
            raise HTTPException(
                422, "无法取得该月份合约的完整快照和分钟线，请检查代码与网络"
            )
    elif s not in items:
        raise HTTPException(404, "请先选择监控中的合约")
    elif op == "remove":
        if s in MAIN:
            raise HTTPException(400, "默认主连不可删除")
        if items[s]["book"]["pending"]:
            raise HTTPException(409, "有待复核的预测，复核后可移除")
        store.write(
            "sentinel_archive",
            s,
            {k: items[s][k] for k in ("cost", "book", "limited", "levels")},
        )
        del items[s]
    elif op == "cost":
        if command.cost is None:
            raise HTTPException(400, "请输入 0 到 100 点的往返成本")
        items[s].update(cost=command.cost, anchor=None)
        scan(state, cost_symbol=s)
        if items[s]["minute_problem"] or items[s].get("audit", {}).get("error"):
            raise HTTPException(422, "多源核验未通过，已保留原有成本")
    else:
        levels = items[s]["levels"]
        price = command.price
        if price is None:
            raise HTTPException(400, "请输入有效价格")
        level = {
            "name": f"自设价位 {price:g}",
            "price": price,
            "direction": command.direction,
        }
        if op == "pin":
            if len(levels) >= 12 or level in levels:
                raise HTTPException(400, "同向同价不能重复，每个合约最多 12 个价位")
            levels.append(level)
        elif level in levels:
            levels.remove(level)
        # Editing a pin must not create a blind interval for all other levels.
        if anchor := items[s]["anchor"]:
            automatic = [
                l for l in anchor["levels"] if not l["name"].startswith("自设价位")
            ]
            anchor["levels"] = [*levels, *automatic]
        items[s]["cooldown"] = {
            k: v
            for k, v in items[s]["cooldown"].items()
            if not k.startswith(level["name"] + "/")
        }
    return state


@router.post("")
def update(command: Command):
    with lock:
        state = configure(read(), command)
        save(state)
        return view(state)
