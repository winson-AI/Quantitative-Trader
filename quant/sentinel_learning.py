"""Durable two-session experiments and forward-only, observation-first filters."""

import json
import logging
from datetime import datetime
from hashlib import sha256
from threading import Lock
from zoneinfo import ZoneInfo

from . import learning_data as data
from . import signal_fit as fit
from . import store, twoday
from .sessions import market_clock

ZONE = ZoneInfo("Asia/Shanghai")
log = logging.getLogger(__name__)
busy = set()
_lock = Lock()


def _digest(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _current(symbol):
    return store.get("sentinel_review", symbol, {})


def _identifier(report):
    return _digest([fit.VERSION, report["id"]])


def _area(symbol):
    return "learning_trials/" + symbol


def _fit(report, now):
    symbol, cost = report["symbol"], report["cost"]
    dates = twoday.sessions("CFFEX", report["through"], data.LENGTH)
    if not dates or dates[-2:] != report["dates"]:
        raise ValueError("交易日历无法覆盖完整训练及留出区间")
    days = data.history(symbol, dates[:-2], now)
    train = days[: data.TRAIN]
    # Persist the selected rule before opening the held-out minutes. A
    # correction to the test pair cannot trigger another parameter search.
    train_id = _digest([fit.VERSION, symbol, cost, train])
    frozen = store.get("learning_frozen", train_id)
    if not frozen:
        frozen = fit.select(
            [b for d in train for b in d["bars"]], dates[: data.TRAIN], cost
        )
        frozen.update(train_id=train_id, locked_at=datetime.now(ZONE).isoformat())
        store.write("learning_frozen", train_id, frozen)
    pair = store.get("learning_input", symbol, {})
    if pair.get("id") != report["id"]:
        raise ValueError("等待本轮已核验的 480 根分钟线")
    if pair.get("digest") != _digest(pair["bars"]):
        raise ValueError("留出分钟线指纹不匹配")
    data.verify_pair(report, pair["bars"], now)
    later = [b for d in days[data.TRAIN :] for b in d["bars"]]
    trial = fit.validate(frozen, later, pair["bars"], dates, cost)
    sources = {"中金所", "新浪", "天勤"}
    for d in report["validation"]:
        sources.update(d["sources"])
    trial.update(
        id=_identifier(report),
        report_id=report["id"],
        symbol=symbol,
        cost=cost,
        through=report["through"],
        created=datetime.now(ZONE).isoformat(),
        sources=sorted(sources),
        history_hash=_digest(days),
        pair_hash=_digest(pair["bars"]),
        contracts={d["day"]: d["contract"] for d in days + report["validation"]},
    )
    return trial


def _process(symbol, now):
    state = _current(symbol)
    report = state.get("latest")
    if state.get("error") or not report or len(report.get("validation", [])) != 2:
        return
    key = _identifier(report)
    status = store.get("learning_state", symbol, {})
    if status.get("target") == key and (
        not status.get("error") or status["retry"] > now.timestamp()
    ):
        return
    busy.add(symbol)
    try:
        trial = store.get(_area(symbol), key) or _fit(report, now)
        if _current(symbol) != state:
            return
        if "experiment" not in trial:
            # Carry matched forward observations across consecutive approvals
            # of the identical rule at the identical cost. Never recycle an
            # unsuccessful trial as evidence for a new rule.
            prior = store.get(_area(symbol), status["id"]) if status.get("id") else None
            consecutive = (
                prior
                and trial["accepted"]
                and prior["accepted"]
                and all(prior[k] == trial[k] for k in ("cost", "version", "rule"))
                and trial["through"] == twoday.next_date("CFFEX", prior["through"])
            )
            trial["experiment"] = (
                prior.get("experiment", prior["id"]) if consecutive else trial["id"]
            )
        writes = [(_area(symbol), key, trial)]
        if trial["accepted"] or trial["blocked"]:
            # A quarantine is recorded separately from eligible predictors.
            writes.append(
                (
                    "learning_experience/" + symbol,
                    key,
                    {
                        "through": trial["through"],
                        "cost": trial["cost"],
                        "trial": key,
                        "approved_rule": trial["rule"] if trial["accepted"] else None,
                        "blocked": trial["blocked"],
                    },
                )
            )
        writes.append(
            ("learning_state", symbol, {"target": key, "id": key, "error": ""})
        )
        store.write_many(writes)
    except Exception as exc:
        log.exception("Signal calibration failed for %s", symbol)
        msg = str(exc) if isinstance(exc, ValueError) else "历史数据获取或优化失败"
        store.write(
            "learning_state",
            symbol,
            {**status, "target": key, "error": msg, "retry": now.timestamp() + 900},
        )
    finally:
        busy.discard(symbol)


def run(now, stop=None):
    """Run outside the polling lock. A failed instrument retries independently."""
    if not _lock.acquire(False):
        return
    try:
        if market_clock("CFFEX", now)["state"] != "closed":
            return
        for s in data.SYMBOLS:
            if (stop and stop.is_set()) or not store.get("sentinel", "current", {}).get(
                "enabled"
            ):
                break
            _process(s, now)
    finally:
        _lock.release()


def worker(stop):
    while not stop.wait(15):
        try:
            run(datetime.now(ZONE), stop)
        except Exception:
            log.exception("Background learning interrupted")


def _forward(trial, rows):
    """Matched subset and unfiltered controls have the same forecast clock."""
    calls = [
        r
        for r in reversed(rows)
        if r.get("experiment") == trial.get("experiment", trial["id"])
    ]
    settled = [r for r in calls if r["status"] == "已复核"]
    kept = [r for r in settled if r["matched"]]
    missed = sum(r["status"] == "漏评" and r["matched"] for r in calls)

    def measure(xs):
        return fit.stats([{**r, "gross": round(r["net"] + r["cost"], 8)} for r in xs])

    before, after = measure(settled), measure(kept)
    passed = (
        trial["accepted"]
        and not missed
        and len({r["time"][:10] for r in kept}) >= 2
        and not fit._pass({"before": before, "after": after}, 12, "在线")
    )
    return {**after, "missed": missed, "before": before}, passed


def summary(symbol, cost, clock=None):
    if symbol not in data.SYMBOLS:
        return None
    status = store.get("learning_state", symbol, {})
    latest = store.get(_area(symbol), status["id"]) if status.get("id") else None
    result = {
        "latest": latest,
        "active": False,
        "busy": symbol in busy,
        "error": status.get("error", ""),
        "history": [],
        "current": False,
        "shadow": {"samples": 0, "wins": 0, "net": 0.0, "missed": 0},
    }
    if not latest:
        return result
    report = _current(symbol)
    same = latest["report_id"] == (report.get("latest") or {}).get("id")
    result["current"] = bool(
        same
        and not report.get("error")
        and latest["cost"] == cost
        and latest["version"] == fit.VERSION
        and not (
            clock and twoday.due("CFFEX", latest["through"], clock["last_close_date"])
        )
    )
    if report.get("error"):
        result["error"] = "本轮跨源核验未通过，保留上次结果"
    shadow, passed = _forward(latest, store.recent("sentinel_calls/" + symbol, 100))
    result.update(shadow=shadow, active=passed and result["current"])
    result["history"] = [
        {
            **{k: v[k] for k in ("through", "label", "accepted", "blocked", "cost")},
            "samples": v["test"]["after"]["samples"],
            "net": v["test"]["after"]["net"],
        }
        for v in store.recent(_area(symbol), 11)
        if v["id"] != latest["id"]
    ][:10]
    return result


def policy(learning, clock):
    """Restrict only current, validated trials. Never manufacture a new signal."""
    if not learning or not learning["latest"]:
        return None
    trial = learning["latest"]
    if not learning["current"] or twoday.due(
        "CFFEX", trial["through"], clock["last_close_date"]
    ):
        return {"id": None, "blocked": trial["blocked"], "active": False}
    return {
        "id": trial.get("experiment", trial["id"]),
        "rule": trial["rule"],
        "blocked": trial["blocked"],
        "active": learning["active"],
    }


def restriction(item, side):
    p = item.get("_policy")
    if not p or side not in ("long", "short"):
        return ""
    if side in p["blocked"]:
        if not p["id"]:
            return "等待有效复验，延续上次该方向的观察限制"
        return "该方向连续三段回放亏损，仅观察至下轮复验"
    if p["active"] and not fit.matches(p["rule"], item["analysis"]):
        return "未通过在线复核后的策略过滤，仅观察"
    return ""
