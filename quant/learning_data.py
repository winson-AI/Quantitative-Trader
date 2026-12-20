"""Verified training days. Never infer yesterday's contract from today's code."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from . import alternate_futures, cffex, intraday, reconcile, store, twoday
from .sessions import market_clock

LENGTH = 60
TRAIN = 46
SYMBOLS = ("IF0", "IH0", "IC0", "IM0")


def _exchange(day):
    rows = store.get("learning_exchange", day)
    if not rows:
        rows = cffex.official(day)
        store.write("learning_exchange", day, rows)
    return rows


def _partial_extreme(day, symbol, daily, exchange, error):
    """Resolve a truncated tape with one conflicting high or low.

    The alias must uniquely match one of all four explicit Sina contracts,
    including volume, open interest and price. No quoted extreme is used to
    repair the TQ bars. The entire TQ day must still agree with the exchange.
    """
    months = {
        code: row
        for code, row in exchange.items()
        if code.startswith(symbol[:2])
        and cffex.MONTH.fullmatch(code)
        and row["date"] == day
        and row["contract"] == code
    }
    candidates = [
        r
        for r in months.values()
        if daily["open"] == r["open"]
        and r["low"] <= daily["low"] <= daily["high"] <= r["high"]
        and (r["high"] == daily["high"]) != (r["low"] == daily["low"])
        and 0 < daily["volume"] < r["volume"]
        and daily["oi"] != r["oi"]
        and daily["price"] != r["price"]
    ]
    if len(months) != 4 or len(candidates) != 1:
        raise ValueError(error)
    row = candidates[0]
    snapshots = {}
    for code, ref in sorted(months.items()):
        named = cffex.sina_daily(code, [day]).get(day)
        if (
            not named
            or named.get("contract") != code
            or named.get("date") != day
            or not 0 < named["volume"] < ref["volume"]
            or named["open"] != ref["open"]
            or not ref["low"] <= named["low"] <= named["high"] <= ref["high"]
            or reconcile._same(named, daily) != (code == row["contract"])
        ):
            raise ValueError(error)
        snapshots[code] = named
    return dict(
        row,
        arbitration={
            "kind": "partial_extreme",
            "symbol": symbol,
            "continuous": daily,
            "dated": snapshots[row["contract"]],
            "months": snapshots,
            "exchange": row,
            "minuteSource": "天勤",
        },
    )


def _confirm(day, symbol, daily, exchange):
    row = cffex.match(symbol, exchange, day, daily, None, None)
    if row and daily and reconcile._same(daily, row):
        return row
    # Some archived Sina daily records end intraminute or retain pre-delivery
    # OI. They may identify a month, never supply a replacement price or bar.
    error = f"{day} {symbol} 合约月份或日线数据未通过交叉核验"
    if not daily or daily.get("date") != day or daily.get("contract") is not None:
        raise ValueError(error)
    candidates = [
        r
        for code, r in exchange.items()
        if code.startswith(symbol[:2])
        and cffex.MONTH.fullmatch(code)
        and r["contract"] == code
        and r["date"] == day
        and all(r[k] == daily[k] for k in ("open", "high", "low"))
    ]
    if not candidates:
        return _partial_extreme(day, symbol, daily, exchange, error)
    if len(candidates) != 1:
        raise ValueError(error)
    row = candidates[0]
    code = row["contract"]
    if (
        row["oi"] == 0 < daily["oi"]
        and daily["volume"] == row["volume"]
        and daily["price"] == row["price"]
    ):
        if "expiry" not in row:
            # Older archives did not store the exchange expiry field.
            fresh = cffex.official(day).get(code)
            if (
                not fresh
                or fresh.get("date") != day
                or fresh.get("contract") != code
                or not reconcile._same(fresh, row)
            ):
                raise ValueError(error)
            row = fresh
        if row.get("expiry") != day:
            raise ValueError(error)
        kind = "expiry_oi"
    elif (
        0 < daily["volume"] < row["volume"]
        and daily["price"] != row["price"]
        and daily["oi"] != row["oi"]
    ):
        kind = "partial_daily"
    else:
        raise ValueError(error)
    dated = cffex.sina_daily(code, [day]).get(day)
    if (
        not dated
        or dated["contract"] != code
        or dated["date"] != day
        or not reconcile._same(daily, dated)
    ):
        raise ValueError(error)
    return dict(
        row,
        arbitration={
            "kind": kind,
            "symbol": symbol,
            "continuous": daily,
            "dated": dated,
            "exchange": row,
            "minuteSource": "天勤",
        },
    )


def _verify_conflict(proof, bars):
    """Require a physical explanation in the same complete TQ minute tape."""
    daily = proof["continuous"]
    if proof["kind"] == "expiry_oi":
        if abs(daily["oi"] - bars[-2]["oi"]) <= bars[-1]["volume"]:
            return bars[-1]["time"]
    elif proof["kind"] in ("partial_daily", "partial_extreme"):
        # A partial snapshot must fit inside the exact minute identified by
        # cumulative lots. OI can change by at most one lot per lot traded.
        volume = 0
        for i, bar in enumerate(bars):
            traded = daily["volume"] - volume
            if i and 0 < traded < bar["volume"]:
                # A conflicting snapshot is retained as evidence only. Verify
                # the archive's own extremes before the observed interruption.
                expected = (
                    proof["exchange"] if proof["kind"] == "partial_extreme" else daily
                )
                if (
                    bar["low"] <= daily["price"] <= bar["high"]
                    and abs(daily["oi"] - bars[i - 1]["oi"]) <= traded
                    and abs(daily["oi"] - bar["oi"]) <= bar["volume"] - traded
                    and max(b["high"] for b in bars[:i]) == expected["high"]
                    and min(b["low"] for b in bars[:i]) == expected["low"]
                ):
                    return bar["time"]
                break
            volume += bar["volume"]
    raise ValueError(f"{daily['date']} 新浪差异无法由天勤分钟成交记录解释")


def _verify(rows, day, now, reference):
    bars = reconcile.complete(rows, day, now)
    if len(bars) != 240 or not reconcile._same(reconcile._summary(bars), reference):
        raise ValueError(f"{day} {reference['contract']} 分钟线缺失或与日统计不符")
    intraday._segments(bars)
    if proof := reference.get("arbitration"):
        proof["matchedMinute"] = _verify_conflict(proof, bars)
    return bars


def history(symbol: str, dates: list[str], now: datetime) -> list[dict]:
    """Resolve each date using the continuous daily record and the exchange.

    Cache only complete, cross-checked days. Recheck the contract mapping
    against a fresh daily tape even when no minute downloads are needed.
    """
    if (
        symbol not in SYMBOLS
        or not dates
        or dates != twoday.sessions("CFFEX", dates[-1], len(dates))
    ):
        raise ValueError("历史区间需为连续完整的交易日")
    today = market_clock("CFFEX", now)["last_close_date"]
    if dates[-1] > today:
        raise ValueError("历史数据含未收盘交易日")
    series = cffex.sina_daily(symbol, dates)
    with ThreadPoolExecutor(max_workers=3) as pool:
        exchange = dict(zip(dates, pool.map(_exchange, dates), strict=True))
    result = {}
    by_code = defaultdict(list)
    area = "learning_minutes/" + symbol
    for day in dates:
        reference = _confirm(day, symbol, series.get(day), exchange[day])
        code = reference["contract"]
        cached = store.get(area, day)
        if (
            isinstance(cached, dict)
            and cached.get("day") == day
            and cached.get("contract") == code
        ):
            try:
                _verify(cached["bars"], day, now, reference)
                if cached.get("arbitration") == reference.get("arbitration"):
                    result[day] = cached
                    continue
            except (ValueError, KeyError, TypeError):
                pass
        by_code[code].append((day, reference))
    # Anchor at each contract's last missing close, including expired contracts.
    # Use trading-day offsets so gaps in the cache still span the correct window.
    positions = {day: i for i, day in enumerate(dates)}
    for code, missing in by_code.items():
        first, last = missing[0][0], missing[-1][0]
        count = (positions[last] - positions[first] + 1) * 240
        raw = alternate_futures.fetch_history(code, now, count, through=last)
        grouped = defaultdict(list)
        for b in raw:
            grouped[b["time"][:10]].append(b)
        for day, reference in missing:
            bars = _verify(grouped[day], day, now, reference)
            result[day] = {"day": day, "contract": code, "bars": bars}
            if "arbitration" in reference:
                result[day]["arbitration"] = reference["arbitration"]
        store.write_many([(area, d, result[d]) for d, _ in missing])
    return [result[d] for d in dates]


def verify_pair(report, bars, now):
    """Require the exact two days verified by the live reconciliation path."""
    dates = report["dates"]
    days = report["validation"]
    if (
        len(dates) != 2
        or dates != twoday.sessions("CFFEX", report["through"])
        or dates != [d["day"] for d in days]
        or len(bars) != 480
    ):
        raise ValueError("缺少双日核验依据")
    for d in days:
        daily = reconcile.complete(bars, d["day"], now)
        if (
            not daily
            or len(set(d["sources"])) < 2
            or d["selected"] not in d["sources"]
            or not cffex.MONTH.fullmatch(d["contract"])
            or d["contract"][:2] != report["symbol"][:2]
        ):
            raise ValueError("留出数据缺少独立来源")
        row = reconcile._summary(daily)
        if (row["price"], row["volume"], row["oi"]) != (
            d["close"],
            d["volume"],
            d["oi"],
        ):
            raise ValueError("留出数据与验证记录不一致")
    if intraday.replay(bars, report["cost"]) != report["replay"]:
        raise ValueError("无法复现原始两日回归")
