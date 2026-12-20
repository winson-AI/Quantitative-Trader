"""Confirm each contract/date independently; never merge different minute series."""

import logging
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

from . import alternate_futures, cffex, eastmoney_futures, vendor_futures
from .sentinel_review import _window
from .sessions import market_clock

log = logging.getLogger(__name__)


def safe(fn, *args, **kwargs):
    """One unavailable provider cannot discard results from other providers."""
    try:
        return fn(*args, **kwargs)
    except (ValueError, TimeoutError, OSError) as exc:
        log.warning(
            "Futures data unavailable: %s (%s)",
            getattr(fn, "__name__", "source"),
            type(exc).__name__,
        )
        return {}
    except Exception:
        log.warning(
            "Futures data unavailable: %s",
            getattr(fn, "__name__", "source"),
            exc_info=True,
        )
        return {}


def _summary(bars):
    return {
        "open": bars[0]["open"],
        "high": max(b["high"] for b in bars),
        "low": min(b["low"] for b in bars),
        "price": bars[-1]["close"],
        "volume": sum(b["volume"] for b in bars),
        "oi": bars[-1]["oi"],
    }


def complete(sequence, day, now):
    """No zero padding or extension across missing minutes."""
    if not sequence:
        return []
    try:
        return _window(
            sequence,
            [day],
            now.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S"),
        )
    except (KeyError, TypeError, ValueError):
        return []


def _same(row, expected):
    return (
        cffex.identity(row) == cffex.identity(expected)
        and row["price"] == expected["price"]
    )


def _closing(row, day):
    return row and row["time"][:10] == day and row["time"][11:] >= "15:00:00"


def _plan(symbol, day, records, series, primary, other, universe, binding):
    if binding and (
        not cffex.MONTH.fullmatch(binding)
        or binding[:2] != symbol[:2]
        or (len(symbol) == 6 and symbol != binding)
    ):
        raise ValueError("月份合约不匹配")
    daily = series.get(day)
    row = cffex.match(symbol, records, day, daily, primary, other)
    if not row and not daily and not _closing(primary, day) and binding:
        row = records.get(binding)
    # Without an exchange file, require a dated contract established by a
    # previous verification or a unique, same-day snapshot, plus an independent
    # provider below. Never infer a contract from the largest trading volume.
    if not records:
        code = symbol if len(symbol) == 6 else binding
        if not code and daily:
            matches = [
                c
                for c, q in universe.items()
                if c.startswith(symbol[:2])
                and _closing(q, day)
                and cffex.identity(q) == cffex.identity(daily)
            ]
            if len(matches) == 1:
                code = matches[0]
        if code and daily:
            row = {**daily, "contract": code}
        elif code and _closing(universe.get(code), day):
            row = {**universe[code], "contract": code, "provider": "东方财富"}
    if not row:
        raise ValueError(f"{day} 缺少中金所日统计或无法唯一确认月份合约")
    contract = row["contract"]
    checks = {row["provider"]: row["price"]}
    sources = [row["provider"]]
    book = None
    for provider, candidate in (
        ("新浪", daily),
        ("新浪", primary),
        ("东方财富", universe.get(contract)),
        ("九期网", other),
    ):
        if not candidate:
            continue
        if candidate is not daily and not _closing(candidate, day):
            continue
        if candidate.get("contract") and candidate["contract"] != contract:
            continue
        if cffex.identity(candidate) != cffex.identity(row):
            continue
        if provider in checks and checks[provider] != candidate["price"]:
            # Multiple endpoints of a single provider are never extra votes.
            checks[provider + "快照"] = candidate["price"]
        else:
            checks[provider] = candidate["price"]
        if not _same(candidate, row):
            continue
        if provider not in sources:
            sources.append(provider)
        if "bid" in candidate and (not book or candidate is primary):
            book = {
                **candidate,
                "symbol": symbol,
                "provider": provider,
                "contract": contract,
            }
    return {
        "day": day,
        "contract": contract,
        "row": row,
        "checks": checks,
        "sources": sources,
        "book": book,
    }


def _choose(plan, primary, alternate, eastern, now):
    """Prefer a whole, reproducible, exchange-consistent session on disagreement."""
    day, expected = plan["day"], plan["row"]
    raw = complete(primary, day, now)
    original = _summary(raw) if raw else None
    sources = list(plan["sources"])
    source = None
    checks = dict(plan["checks"])
    selected = []
    if original:
        checks["新浪分钟"] = original["price"]
    for name, seq in (("天勤", alternate), ("东方财富", eastern)):
        candidate = complete(seq, day, now)
        if not candidate:
            continue
        agg = _summary(candidate)
        checks[name + "分钟"] = agg["price"]
        if _same(agg, expected):
            if name not in sources:
                sources.append(name)
            if not selected:
                selected, source = candidate, name
    if original and _same(original, expected):
        if "新浪" not in sources:
            sources.append("新浪")
        selected, source = raw, "新浪"
    if len(sources) < 2:
        raise ValueError(f"{day} {plan['contract']} 缺少第二个独立来源确认")
    if not selected:
        raise ValueError(f"{day} {plan['contract']} 缺少与日统计一致的完整分钟序列")
    return selected, {
        "day": day,
        "contract": plan["contract"],
        "sources": sources,
        "prices": checks,
        "selected": source,
        "close": expected["price"],
        "volume": expected["volume"],
        "oi": expected["oi"],
        "raw": original,
        "replaced": source != "新浪",
        "minutes": len(selected),
    }


def check(packs, quotes, dates, now, bindings=None):
    """Batch external requests; each symbol succeeds or remains quarantined alone.

    packs carries raw, unmodified primary minutes. Only previously verified
    same-date contract bindings can be reused, never the prior closing price.
    """
    if now.utcoffset() is None:
        raise ValueError("缺少时区")
    now = now.astimezone(ZoneInfo("Asia/Shanghai"))
    if len(dates) != 2 or dates[0] >= dates[1] or dates[-1] > now.date().isoformat():
        return {s: {"error": "交易日历不足"} for s in packs}
    results, plans = {}, {}
    bindings = bindings or {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        submit = lambda fn, *args: pool.submit(safe, fn, *args)
        official = {d: submit(cffex.official, d) for d in dates}
        daily = {s: submit(cffex.sina_daily, s, dates) for s in packs}
        vendor = submit(vendor_futures.fetch_closes, list(packs))
        east = submit(eastmoney_futures.fetch_universe)
        for s in packs:
            try:
                plans[s] = [
                    _plan(
                        s,
                        d,
                        official[d].result(),
                        daily[s].result(),
                        quotes.get(s),
                        vendor.result().get(s),
                        east.result(),
                        bindings.get(s, {}).get(d),
                    )
                    for d in dates
                ]
            except (KeyError, ValueError, TypeError) as exc:
                results[s] = {"error": str(exc) or "行情校验失败"}
        codes = sorted({p["contract"] for ps in plans.values() for p in ps})
        count = 720 if market_clock("CFFEX", now)["state"] in ("open", "break") else 480
        tq = (
            safe(alternate_futures.fetch_bundle, codes, now, count=count)
            if codes
            else {}
        )
        # A partial socket response must not drop unrelated instruments. Retry
        # only the missing dated series on separate connections, once.
        retry = {
            code: pool.submit(
                safe, alternate_futures.fetch_bundle, [code], now, count=count
            )
            for code in codes
            if code not in tq
        }
        for code, job in retry.items():
            if bars := job.result().get(code):
                tq[code] = bars
        rescue = {}
        for s, ps in plans.items():
            for p in ps:
                contract = p["contract"]
                if any(
                    (b := complete(sequence, p["day"], now))
                    and _same(_summary(b), p["row"])
                    for sequence in (
                        [packs[s], tq.get(contract)]
                        if len(p["sources"]) >= 2
                        else [tq.get(contract)]
                    )
                ):
                    continue
                if contract not in rescue:
                    rescue[contract] = submit(
                        eastmoney_futures.fetch_minutes, contract, now
                    )
        # A rolling feed can return a short or unavailable window outside
        # market hours. Ask for the exact past close only on that failure.
        # This is the same TQ provider, never an extra independent vote.
        selected, anchored = {}, {}
        for s, ps in plans.items():
            for p in ps:
                day, code = p["day"], p["contract"]
                east = rescue[code].result() if code in rescue else []
                try:
                    selected[s, day] = _choose(p, packs[s], tq.get(code), east, now)
                except ValueError:
                    if (
                        market_clock("CFFEX", now)["state"] == "closed"
                        and (code, day) not in anchored
                    ):
                        anchored[code, day] = pool.submit(
                            safe,
                            alternate_futures.fetch_history,
                            code,
                            now,
                            240,
                            through=day,
                        )
        for s, ps in plans.items():
            audit = []
            verified = []
            try:
                for p in ps:
                    day, code = p["day"], p["contract"]
                    if (s, day) in selected:
                        bars, entry = selected[s, day]
                    else:
                        job = anchored.get((code, day))
                        bars, entry = _choose(
                            p,
                            packs[s],
                            job.result() if job else tq.get(code),
                            rescue[code].result() if code in rescue else [],
                            now,
                        )
                    audit.append(entry)
                    verified.extend(bars)
                results[s] = {
                    "error": "",
                    "days": audit,
                    "bars": verified,
                    "quote": ps[-1]["book"],
                }
            except (KeyError, ValueError, TypeError) as exc:
                results[s] = {"error": str(exc) or "未取得有效的交叉验证结果"}
    return results
