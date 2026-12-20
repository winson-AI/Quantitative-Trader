"""Scheduled last-two-session comparisons. Only explicit adoption changes rules."""

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi import APIRouter, HTTPException

from . import desk, store, tuning, twoday
from .catalog import INDICES
from .sessions import market_clock
from .strategies import PARAMS, normalize_params

router = APIRouter(prefix="/api/review")
lock = threading.Lock()
log = logging.getLogger(__name__)
RETRY_SECONDS = 900


def key(symbol, strategy, version):
    return f"review/{symbol}/{strategy}/{version or 'default'}"


def _report(
    symbol,
    strategy,
    version,
    original,
    params,
    fee,
    comparison,
    fingerprint,
    source,
    created,
    kind,
):
    return {
        "symbol": symbol,
        "strategy": strategy,
        "version": version,
        "id": uuid4().hex,
        "created": created,
        "kind": kind,
        "original": original,
        "params": params,
        "fee": fee,
        "fingerprint": fingerprint,
        "source": source,
        **comparison,
    }


def _success(area, report):
    prior = store.get("review_status", area, {})
    meta = {
        "error": "",
        "checked": report["created"],
        "last": report["dates"][-1],
        "fingerprint": report["fingerprint"],
    }
    rows = [("review_status", area, meta)]
    if (
        prior.get("fingerprint") != report["fingerprint"]
        or prior.get("last") != meta["last"]
    ):
        rows.append((area, report["id"], report))
    return rows


def adoption_rows(run):
    """Store the validated starting window in the same transaction as adoption."""
    if not run.get("two_day"):
        return []
    report = _report(
        run["symbol"],
        run["strategy"],
        run["id"],
        run["original"],
        run["params"],
        run["fee"],
        run["two_day"],
        run["fingerprint"],
        run["market_data"]["source"],
        run["created"],
        "adoption",
    )
    return _success(key(run["symbol"], run["strategy"], run["id"]), report)


def _due(market, through, status):
    return bool(status.get("error")) or twoday.due(
        market, status.get("last", ""), through
    )


@router.get("/{symbol}/{strategy}")
def context(symbol: str, strategy: str):
    asset = tuning._asset(symbol, strategy)
    version = tuning._active(symbol, strategy).get("id")
    area = key(symbol, strategy, version)
    status = store.get("review_status", area, {})
    history = store.recent(area, 12)
    market = asset["market"]
    through = market_clock(market, desk.now_utc())["last_close_date"]
    due = _due(market, through, status)
    return {
        "version": version,
        "latest": history[0] if history else None,
        "history": history,
        "error": status.get("error", "") if through else "交易日历待更新",
        "checked": status.get("checked"),
        "due": due,
        "through": through,
        "next_date": through
        if due
        else twoday.next_date(market, status.get("last", "")),
    }


def _target(market, symbol, strategy, active, now, manual):
    through = market_clock(market, now)["last_close_date"]
    version = active.get("id")
    area = key(symbol, strategy, version)
    status = store.get("review_status", area, {})
    if not manual:
        if not through or not _due(market, through, status):
            return None
        retry_after = status.get("retry_after", 0)
        if now.timestamp() < retry_after and through == status.get("attempt_date"):
            return None
    return (strategy, version, area, status)


def _compare(asset, target, bars, through, source, fingerprint, manual):
    symbol = asset["symbol"]
    strategy, version, area, _ = target
    if version:
        run = tuning._find(symbol, strategy, version)
        original, params, fee = run["original"], run["params"], run["fee"]
    else:
        params = original = normalize_params(strategy)
        fee = 10
    comparison = twoday.daily(
        bars, strategy, fee, original, params, asset["market"], through
    )
    created = desk.now_utc()
    if through != market_clock(asset["market"], created)["last_close_date"]:
        raise ValueError("复验期间交易日已变化，需要重新获取数据")
    report = _report(
        symbol,
        strategy,
        version,
        original,
        params,
        fee,
        comparison,
        fingerprint,
        source,
        created.isoformat(),
        "manual" if manual else "auto",
    )
    return _success(area, report)


def _update(asset, targets, now, manual=False):
    # Download once per asset, independent of the dashboard cache. A failed
    # review cannot invalidate the last usable dashboard or replace a rule.
    through = market_clock(asset["market"], now)["last_close_date"]
    problem = ""
    try:
        if not through:
            raise ValueError("交易日历待更新")
        data = desk.fetch_bars(asset, through=through)
        if not data["verified"]:
            raise ValueError("行情复核未通过")
        bars = [b for b in data["bars"] if b["date"] <= through]
        if not bars or bars[-1]["date"] != through:
            raise ValueError(f"尚未取得 {through} 的收盘数据")
        fingerprint = tuning._fingerprint(bars)
    except ValueError as exc:
        problem = str(exc)[:140] or "行情校验失败"
    except Exception:
        log.exception("Failed to fetch review data for %s", asset["symbol"])
        problem = "联网失败，未采用旧缓存"

    for target in targets:
        strategy, version, area, status = target
        error = problem
        if not error:
            try:
                rows = _compare(
                    asset, target, bars, through, data["source"], fingerprint, manual
                )
            except ValueError as exc:
                error = str(exc)[:140] or "两日回归数据不完整"
            except Exception:
                log.exception("Two-session comparison failed for %s", area)
                error = "规则或数据无法验证"
        if error:
            rows = [
                (
                    "review_status",
                    area,
                    status
                    | {
                        "error": error,
                        "checked": now.isoformat(),
                        "retry_after": now.timestamp() + RETRY_SECONDS,
                        "attempt_date": through,
                    },
                )
            ]
        # A user can change rules while network requests are in flight.
        with desk.sync_lock:
            if tuning._active(asset["symbol"], strategy).get("id") != version:
                if manual:
                    raise HTTPException(409, "规则已变更，请重新加载当前版本")
                continue
            store.write_many(rows)
        if error and manual:
            raise HTTPException(503, error + "。已保留上次成功结果和当前规则。")


@router.post("/{symbol}/{strategy}")
def refresh(symbol: str, strategy: str):
    with lock:
        asset = tuning._asset(symbol, strategy)
        now = desk.now_utc()
        target = _target(
            asset["market"],
            symbol,
            strategy,
            tuning._active(symbol, strategy),
            now,
            True,
        )
        _update(asset, [target], now, manual=True)
        return context(symbol, strategy)


def schedule(now):
    if not lock.acquire(False):
        return
    try:
        rules = store.items("rules")
        assets = desk.watch() + [a for a in INDICES if rules.get(a["symbol"])]
        pending = []
        for asset in assets:
            symbol = asset["symbol"]
            active = rules.get(symbol, {})
            strategies = active if asset["kind"] == "index" else PARAMS
            targets = []
            for strategy in strategies:
                target = _target(
                    asset["market"],
                    symbol,
                    strategy,
                    active.get(strategy, {}),
                    now,
                    False,
                )
                if target:
                    targets.append(target)
            if targets:
                pending.append((asset, targets))
        if pending:
            with ThreadPoolExecutor(max_workers=4) as pool:
                jobs = [
                    pool.submit(_update, asset, targets, now)
                    for asset, targets in pending
                ]
                for job in jobs:
                    job.result()
    finally:
        lock.release()


def worker(stop):
    # Give the premarket worker priority over bulk history downloads.
    if stop.wait(2):
        return
    while not stop.is_set():
        if desk.sync_lock.locked():
            stop.wait(3)
            continue
        try:
            schedule(desk.now_utc())
        except Exception:
            log.exception("Two-session scheduler failed")
        stop.wait(60)
