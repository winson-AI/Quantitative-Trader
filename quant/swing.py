"""One signal per side and session, in the prior session's known month.

Model selection never observes the holdout. Both sizing paths take the same
entries and exits. Paper-account brakes are deliberately outside the research
tapes so suspension cannot make a losing path appear to meet a drawdown cap.
"""

from collections import defaultdict
from datetime import date, timedelta
from itertools import pairwise, product
from math import sqrt
from statistics import stdev

from . import risk, sessions, swing_cost, swing_data, twoday

VERSION = "swing-1"
CAPITAL, LIMIT, TRAIN, FOLDS = risk.CAPITAL, risk.LIMIT, risk.TRAIN, risk.FOLDS
SIDES = risk.SIDES
# Clock, first bar after signal, scheduled exit (inclusive close index), overnight.
PLANS = {
    "day": ("10:30", 60, 235, False),
    "longnight": ("10:30", 60, 55, True),
    "late": ("14:30", 210, 55, True),
}
RULES = {
    f"{plan}-{mode}-{strength}-{width}": (plan, mode, strength / 100, width)
    for plan, mode, strength, width in product(
        PLANS, ("trend", "fade"), (0, 30), (6, 12)
    )
}


def family(key):
    return "day" if RULES[key][0] == "day" else "night"


def describe(key):
    plan, mode, strength, width = RULES[key]
    end = "次日 10:25" if PLANS[plan][3] else "当日 14:55"
    return f"{PLANS[plan][0]} → {end} · {'顺势' if mode == 'trend' else '反转'} · 强度 {strength:g} · {width} ATR"


def next_day(day):
    t = sessions._session_on_or_beyond(
        date.fromisoformat(day) + timedelta(days=1), timedelta(days=1), sessions._CHINA
    )
    if not t:
        raise ValueError("缺少下一交易日日历")
    return t.isoformat()


def decision(f, side, key):
    if not f or side not in SIDES:
        return False
    plan, mode, strength, _ = RULES[key]
    sign = 1 if side == "long" else -1
    move = f["moves"][-1] * sign * (1 if mode == "trend" else -1)
    return f["time"][11:16] == PLANS[plan][0] and move > strength


def position(f, side, key, entry, contract, fees, multiplier):
    """Size from information at entry only. One lot is always simulated."""
    plan, _, _, width = RULES[key]
    day = f["time"][:10]
    overnight = PLANS[plan][3]
    due = next_day(day) + " 10:25:00" if overnight else day + " 14:55:00"
    return bracket(
        f, side, key, entry, contract, fees, multiplier, due, width * f["atr"]
    )


def bracket(f, side, key, entry, contract, fees, multiplier, due, distance):
    if due[:10] > swing_data.expiry(contract):
        raise ValueError("计划持有超过交割日")
    sign = 1 if side == "long" else -1
    stop = round((entry - sign * distance) * 5) / 5
    target = round((entry + sign * 1.8 * distance) * 5) / 5
    budget = max(
        -swing_cost.fill(side, entry, stop, old, fees, multiplier)["stress"]
        for old in (False, True)
    )
    capacity = min(
        2,
        int(CAPITAL / ((entry + fees["tick"] * (fees["slip"] + 1)) * multiplier)),
        int(CAPITAL * risk.RISK / budget),
    )
    return {
        "time": f["time"],
        "side": side,
        "sign": sign,
        "rule": key,
        "contract": contract,
        "entry": entry,
        "initialStop": stop,
        "stop": stop,
        "target": target,
        "due": due,
        "distance": distance,
        "riskPerLot": budget,
        "dynamicLots": max(1, capacity),
        "overBudget": capacity < 1,
        "multiplier": multiplier,
        "best": 0.0,
        "worst": 0.0,
        "retrace": 0.0,
        "retracePeak": 0.0,
    }


def ratchet(p, close):
    """After a full risk unit, trail by one unit from completed closes."""
    sign = p["sign"]
    if (close - p["entry"]) * sign >= p["distance"]:
        p["stop"] = sign * max(
            sign * p["stop"], round((sign * close - p["distance"]) * 5) / 5
        )


def mark(p, net):
    p["worst"] = min(p["worst"], net)
    p["best"] = max(p["best"], net)
    loss = p["best"] - net
    if loss > p["retrace"]:
        p.update(retrace=loss, retracePeak=p["best"])


def settle(p, price, stamp, reason, fees):
    trade = swing_cost.fill(
        p["side"],
        p["entry"],
        price,
        stamp[:10] != p["time"][:10],
        fees,
        p["multiplier"],
    )
    mark(p, trade["net"])
    return dict(p, **trade, exit=price, exitTime=stamp, exitReason=reason)


def scale(row, lots):
    if lots not in (1, 2) or row["lots"] != 1:
        raise ValueError("波段只允许对单手路径进行一次缩放")
    if lots == 1:
        return row
    result = dict(row, lots=lots)
    for field in (
        "gross",
        "fees",
        "slippage",
        "openFee",
        "closeFee",
        "net",
        "stress",
        "stressFees",
        "stressSlippage",
        "feeZeroSlip",
        "slipStep",
        "worst",
        "best",
        "retrace",
        "retracePeak",
    ):
        result[field] = round(row[field] * lots, 8)
    return result


def _path(p, blocks, fees):
    """Conservative intrabar ordering. A crossed stop fills at the worse open.
    Mark intratrade equity net of liquidation costs, including overnight gaps.
    """
    sign = p["sign"]
    target = sign * p["target"]
    for block in blocks:
        overnight = block[0]["time"][:10] != p["time"][:10]
        at_entry = swing_cost.fill(
            p["side"], p["entry"], p["entry"], overnight, fees, p["multiplier"]
        )["net"]
        slope = p["multiplier"] * (
            1 - sign * fees["overnight" if overnight else "close"] / 10000
        )

        def pnl(signed, at_entry=at_entry, slope=slope):
            return at_entry + (signed - sign * p["entry"]) * slope

        for bar in block:
            if not bar["volume"]:
                continue
            ts = bar["time"]
            stop = p["stop"] * sign
            op = bar["open"] * sign
            low, high = (
                (bar["low"], bar["high"]) if sign > 0 else (-bar["high"], -bar["low"])
            )
            if op <= stop:
                return settle(p, bar["open"], ts, "跳空止损", fees)
            if op >= target:
                return settle(p, p["target"], ts, "目标止盈", fees)
            mark(p, pnl(op))
            if low <= stop:
                # When OHLC cannot order two touches, charge the stop.
                mark(p, pnl(min(target, high)))
                return settle(
                    p,
                    p["stop"],
                    ts,
                    "跟踪止盈" if stop > sign * p["entry"] else "止损",
                    fees,
                )
            if high >= target:
                mark(p, pnl(low))
                return settle(p, p["target"], ts, "目标止盈", fees)
            mark(p, pnl(high))
            mark(p, pnl(low))
            if ts == p["due"]:
                return settle(p, bar["close"], ts, "到期平仓", fees)
            ratchet(p, bar["close"])
    raise ValueError(f"{p['contract']} {p['due']} 无法按时退出")


def _series(day, code):
    bars = day["bars"] if code == day["contract"] else day["previous"].get(code)
    if (
        not bars
        or len(bars) != 240
        or bars[0]["time"] != day["day"] + " 09:31:00"
        or bars[-1]["time"] != day["day"] + " 15:00:00"
    ):
        raise ValueError(day["day"] + " 缺少原月份完整行情 " + code)
    return bars


def tapes(history, fees, multiplier, keys, *, prior=None):
    paths = {s: {k: [] for k in keys[s]} for s in SIDES}
    for i, today in enumerate(history):
        previous = history[i - 1] if i else prior
        if previous is None:
            continue
        day = today["day"]
        code = previous["contract"]
        expiry = previous["expiry"]
        if day > expiry:
            continue
        if previous["day"] >= day or expiry != swing_data.expiry(code):
            raise ValueError("前一交易日月份记录无效")
        bars = _series(today, code)
        signals = {idx: risk.features(bars[idx - 60 : idx]) for idx in (60, 210)}
        cache = {}
        for side in SIDES:
            for key, rows in paths[side].items():
                plan, _, _, width = RULES[key]
                _, idx, end, night = PLANS[plan]
                f = signals[idx]
                if not decision(f, side, key) or not bars[idx]["volume"]:
                    continue
                if night and (i + 1 == len(history) or history[i + 1]["day"] > expiry):
                    continue
                tag = (side, plan, width)
                if tag not in cache:
                    p = position(
                        f, side, key, bars[idx]["open"], code, fees, multiplier
                    )
                    blocks = (
                        [bars[idx:], _series(history[i + 1], code)[:end]]
                        if night
                        else [bars[idx:end]]
                    )
                    cache[tag] = _path(p, blocks, fees)
                rows.append(dict(cache[tag], rule=key))
    return paths


def metrics(rows):
    result = swing_cost.analysis(rows)
    net = peak = dd = pct = 0.0
    daily = defaultdict(float)
    for row in rows:
        # Account peak from earlier trades and the largest internal reversal
        # within this trade are both relevant. They may have different peaks.
        for top, drop in (
            (peak, peak - net - row["worst"]),
            (net + row["retracePeak"], row["retrace"]),
        ):
            dd = max(dd, drop)
            pct = max(pct, 100 * drop / (CAPITAL + top))
        peak = max(peak, net + row["best"])
        net += row["net"]
        daily[row["exitTime"][:10]] += row["stress"]
    result.update(
        drawdown=round(dd, 6),
        ddPct=round(pct, 8),
        returnPct=round(100 * net / CAPITAL, 8),
        overnights=sum(r["overnight"] for r in rows),
        wins=sum(r["net"] > 0 for r in rows),
        avgLots=round(result["lots"] / len(rows), 4) if rows else 0,
        exBest3=round(
            result["stress"] - sum(sorted(daily.values(), reverse=True)[:3]), 6
        ),
        activeDays=len(daily),
        overBudget=sum(r["overBudget"] for r in rows),
    )
    return result


def pair(rows):
    return {
        "fixed": metrics(rows),
        "dynamic": metrics([scale(r, r["dynamicLots"]) for r in rows]),
    }


def window(rows, days):
    # Purge even same-day stops whose originally scheduled overnight exit
    # would cross a training, test or holdout boundary.
    return [r for r in rows if days[0] <= r["time"][:10] and r["due"][:10] <= days[-1]]


def score(rows, days):
    if len(rows) < 60:
        return None
    m = metrics(rows)
    # Include zero-return days and cluster the two sessions of an
    # overnight position by its exit date.
    daily = dict.fromkeys(days, 0.0)
    for row in rows:
        daily[row["exitTime"][:10]] += row["stress"]
    return round(
        (m["stress"] - stdev(daily.values()) * sqrt(len(days)) - m["drawdown"])
        / len(days),
        8,
    )


def select(paths, days):
    scores = {
        k: v
        for k, tape in paths.items()
        if (v := score(window(tape, days), days)) is not None
    }
    winners = {}
    for name in ("day", "night"):
        keys = [k for k in scores if family(k) == name]
        if not keys:
            raise ValueError(name + " 训练不足 60 笔")
        winners[name] = max(keys, key=scores.get)
    winners["roll"] = max(winners.values(), key=scores.get)
    return winners, scores


def better(stats):
    a, b = stats["dynamic"], stats["fixed"]
    return (
        a["stress"] > b["stress"]
        and a["net"] > b["net"]
        and a["drawdown"] <= b["drawdown"]
        and a["ddPct"] <= b["ddPct"]
        and a["stress"] > 0
    )


def walk(history, fees, symbol, *, trace=None):
    days = [d["day"] for d in history]
    if len(days) < 700 or days != risk.dates(twoday.next_date("CFFEX", days[-1]))[:-2]:
        raise ValueError("波段训练必须使用最近三年完整开发区间")
    fees = swing_cost.validate_fees(fees)
    multiplier = risk.MULTIPLIERS[symbol]
    paths = tapes(history, fees, multiplier, {s: RULES for s in SIDES})
    bounds = [TRAIN + i * (len(days) - TRAIN) // FOLDS for i in range(FOLDS + 1)]
    frozen = {
        "version": VERSION,
        "symbol": symbol,
        "fees": fees,
        "capital": CAPITAL,
        "multiplier": multiplier,
        "limitPct": 100 * LIMIT,
        "start": days[0],
        "end": days[-1],
        "trainDays": TRAIN,
        "developmentDays": len(days),
        "priorMonth": {k: history[-1][k] for k in ("day", "contract", "expiry")},
    }
    for side, options in paths.items():
        folds = []
        combined = {"day": [], "night": [], "roll": []}
        for n, (left, right) in enumerate(pairwise(bounds), 1):
            train = days[left - TRAIN : left]
            future = days[left:right]
            winners, _ = select(options, train)
            evidence = {}
            for name, key in winners.items():
                rows = window(options[key], future)
                if trace is not None:
                    trace.append((side, name, n, rows))
                combined[name].extend(rows)
                evidence[name] = pair(rows)
            key = winners["roll"]
            folds.append(
                {
                    "trainStart": train[0],
                    "trainEnd": train[-1],
                    "start": future[0],
                    "end": future[-1],
                    "label": describe(key),
                    "rule": key,
                    "choices": winners,
                    "stats": evidence["roll"],
                    "day": evidence["day"],
                    "night": evidence["night"],
                }
            )
        last = days[-TRAIN:]
        final, scores = select(options, last)
        key = final["roll"]
        training = pair(window(options[key], last))
        # Lock the sizing choice using only the training prefix. The validation
        # windows can veto dynamic sizing but may not replace it after a loss.
        sizing = "dynamic" if better(training) else "fixed"
        stats = [f["stats"][sizing] for f in folds]
        frozen[side] = dict(
            label=describe(key),
            rule=key,
            family=family(key),
            sizing=sizing,
            train=training,
            scores=scores,
            folds=folds,
            positive=sum(m["net"] > 0 for m in stats),
            stressPositive=sum(m["samples"] >= 10 and m["stress"] > 0 for m in stats),
            **{name: pair(rows) for name, rows in combined.items()},
        )
    return frozen


def failures(model, rows, test):
    size = model["sizing"]
    reasons = []
    if size == "dynamic" and (not better(model["train"]) or not better(model["roll"])):
        reasons.append("动态仓位未在训练和滚动中同时提升净利且控制回撤")
    for label, stats, n in (
        ("最终训练", model["train"][size], 60),
        ("滚动", model["roll"][size], 120),
        ("两日留出", test[size], 1),
    ):
        if stats["samples"] < n:
            reasons.append(label + f"不足 {n} 笔")
        if stats["stress"] <= 0:
            reasons.append(label + "压力成本后未盈利")
        if stats["ddPct"] >= LIMIT * 100 or stats["net"] < stats["drawdown"]:
            reasons.append(label + "回撤超限或净利未覆盖回撤")
    if model["roll"][size]["exBest3"] <= 0:
        reasons.append("去掉最佳三日后压力净收益非正")
    if (
        len(model["folds"]) != FOLDS
        or model["stressPositive"] < 6
        or any(f["stats"][size]["samples"] < 10 for f in model["folds"])
    ):
        reasons.append("未满足每轮至少 10 笔且 6 轮压力盈利")
    if any(r["stress"] <= 0 for r in rows):
        reasons.append("留出未逐笔压力盈利")
    if model["family"] == "night" and not test[size]["overnights"]:
        reasons.append("留出无完整隔夜交易")
    return reasons


def validate(frozen, history):
    days = [r["day"] for r in history]
    if len(days) != 2 or [frozen["end"], *days] != twoday.sessions(
        "CFFEX", days[-1], 3
    ):
        raise ValueError("留出须为冻结之后连续的两个交易日")
    paths = tapes(
        history,
        frozen["fees"],
        frozen["multiplier"],
        {s: [frozen[s]["rule"]] for s in SIDES},
        prior=frozen["priorMonth"],
    )
    out = dict(frozen, through=days[-1], testDates=days)
    for side in SIDES:
        model = frozen[side]
        rows = paths[side][model["rule"]]
        test = pair(rows)
        reasons = failures(model, rows, test)
        trades = (
            [scale(r, r["dynamicLots"]) for r in rows]
            if model["sizing"] == "dynamic"
            else rows
        )
        out[side] = dict(
            model, test=test, passed=not reasons, reasons=reasons, trades=trades
        )
    return out
