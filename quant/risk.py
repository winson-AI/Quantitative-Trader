"""Chronological per-contract, per-direction paper books, denominated in CNY.

Only completed minutes are decision inputs. Unit trade paths are independent
of account size. The book processes them in time order, never granting a new
entry until the preceding position has closed.
"""

from collections import defaultdict
from datetime import date, timedelta
from itertools import pairwise

from . import intraday, regime, resonance, sentinel_review, sessions, twoday

VERSION = "risk-2"
TRAIN, FOLDS = 240, 8
CAPITAL = 5_000_000
MULTIPLIERS = {"IF0": 300, "IH0": 300, "IC0": 200, "IM0": 200}
LIMIT = 0.02
RISK = 0.0025
MAX_LOTS = 4
SIDES, WINDOWS = resonance.SIDES, resonance.WINDOWS
# Two prespecified strengths of confirmation, two ATR profiles, three
# horizons, continuation/reversal and two liquidity/regime screens.
RULES = {
    f"{base}/{screen}": (base, screen)
    for base, (_, votes, strength, _, _) in resonance.RULES.items()
    if (votes, strength) in ((2, 0.15), (3, 0.35))
    for screen in ("flow", "er")
}


def dates(through):
    last = date.fromisoformat(through)
    try:
        start = last.replace(year=last.year - 3)
    except ValueError:  # leap day
        start = last.replace(year=last.year - 3, day=28)
    result = []
    while start < last:
        start += timedelta(days=1)
        if start.year not in sessions._CHINA:
            raise ValueError("三年交易日历缺失")
        if sessions._is_session(start, sessions._CHINA):
            result.append(start.isoformat())
    return result


def describe(key):
    base, screen = RULES[key]
    return resonance.describe(base) + (" · 量波+效率" if screen == "er" else " · 量波")


def features(segment):
    bars = segment[-60:]
    f = resonance.features(bars)
    if not f:
        return None
    distance = abs(bars[0]["close"] - bars[0]["open"])
    span = bars[0]["high"] - bars[0]["low"]
    for a, b in pairwise(bars):
        distance += abs(b["close"] - a["close"])
        span += max(a["close"], b["high"]) - min(a["close"], b["low"])
    volume = sum(b["volume"] for b in bars[-25:-5])
    f.update(
        efficiency=abs(f["points"][-1]) / distance if distance else 0,
        volatility=60 * f["atr"] / span if span else 0,
        volumeRatio=4 * sum(b["volume"] for b in bars[-5:]) / volume if volume else 0,
    )
    return f


def allowed(f, key):
    base, screen = RULES[key]
    if f["volumeRatio"] < 0.5 or not 0.5 <= f["volatility"] <= 1.8:
        return False
    if screen == "flow":
        return True
    if base.startswith("trend"):
        return f["efficiency"] >= 0.12
    return f["efficiency"] <= 0.25


def decision(f, side, key):
    if f and allowed(f, key):
        return resonance.decision(f, side, RULES[key][0])


def book():
    return {
        "equity": CAPITAL,
        "peak": CAPITAL,
        "streak": 0,
        "blockedUntil": "",
        "halted": False,
    }


def blocked(account, day):
    return account["halted"] or day <= account["blockedUntil"]


def size(account, unit):
    """No exit prices or realized P&L are inputs to the entry budget."""
    if blocked(account, unit["time"][:10]):
        return 0
    cash = account["equity"]
    remaining = cash - account["peak"] * (1 - LIMIT)
    loss = unit["riskPerLot"]
    lots = min(
        MAX_LOTS, int(min(cash, CAPITAL) / unit["notional"]), int(cash * RISK / loss)
    )
    if cash <= account["peak"] * 0.99 or account["streak"] >= 2:
        lots //= 2
    return max(0, min(lots, int(remaining / loss)))


def prepare(p, key, f, fees, multiplier):
    sign = p["sign"]
    worst = regime.trade(
        p["side"], p["entry"], p["initialStop"], p["time"], p["kind"], fees
    )
    p.update(
        policy=key,
        multiplier=multiplier,
        riskPerLot=-worst["stress"] * multiplier,
        notional=(p["entry"] + sign * fees["tick"] * (fees["slip"] + 1)) * multiplier,
        adverse=p["entry"],
        **{k: f[k] for k in ("efficiency", "volatility", "volumeRatio")},
    )
    return p


def observe(p, price):
    if (price - p["adverse"]) * p["sign"] < 0:
        p["adverse"] = price


def unit_trade(p, price, stamp, reason, fees):
    observe(p, price)
    row = resonance.settle(p, price, stamp, reason, fees)
    row.update(
        {
            k: p[k]
            for k in (
                "multiplier",
                "riskPerLot",
                "notional",
                "efficiency",
                "volatility",
                "volumeRatio",
                "adverse",
            )
        }
    )
    row["rule"] = p["policy"]
    row["worst"] = regime.trade(
        p["side"], p["entry"], p["adverse"], p["time"], p["kind"], fees
    )["net"]
    return row


def post(account, unit, lots):
    """Book one completed trade. Only realized gains establish new peaks."""
    scale = unit["multiplier"] * lots
    r = dict(unit, lots=lots)
    for k in ("gross", "net", "stress", "fees", "slippage", "worst"):
        r[k] = round(unit[k] * scale, 6)
    cash = account["equity"]
    trough = cash + r["worst"]
    peak = account["peak"]
    account["equity"] = round(cash + r["net"], 6)
    account["peak"] = max(peak, account["equity"])
    account["halted"] |= trough <= peak * (1 - LIMIT)
    streak = account["streak"] + 1 if r["net"] < 0 else 0
    until = ""
    if streak >= 3:
        next_day = sessions._session_on_or_beyond(
            date.fromisoformat(r["time"][:10]) + timedelta(days=1),
            timedelta(days=1),
            sessions._CHINA,
        )
        until = next_day.isoformat() if next_day else "9999-12-31"
    account.update(streak=0 if until else streak, blockedUntil=until)
    return dict(
        r,
        equity=account["equity"],
        lossStreak=streak,
        breaker=bool(until),
        blockedUntil=until,
        halted=account["halted"],
        ddPct=100 * (peak - trough) / peak,
    )


def metrics(rows, filtered=0, skipped=0):
    m = regime.metrics(rows)
    n = len(rows)
    total = peak = CAPITAL
    dd = dd_pct = 0.0
    streak = longest = 0
    daily = defaultdict(float)
    for r in rows:
        loss = peak - total - r["worst"]
        dd = max(dd, loss)
        dd_pct = max(dd_pct, 100 * loss / peak)
        total += r["net"]
        peak = max(peak, total)
        streak = streak + 1 if r["net"] < 0 else 0
        longest = max(longest, streak)
        daily[r["time"][:10]] += r["stress"]
    m.update(
        drawdown=round(dd, 6),
        ddPct=round(dd_pct, 8),
        returnPct=100 * m["net"] / CAPITAL,
        maxLossStreak=longest,
        accountDdPct=max((r["ddPct"] for r in rows), default=0.0),
        breakers=sum(r["breaker"] for r in rows),
        filtered=filtered,
        skipped=skipped,
        avgLots=round(sum(r["lots"] for r in rows) / n, 3) if n else 0,
        maxLots=max((r["lots"] for r in rows), default=0),
        activeDays=len(daily),
        exBest3=round(m["stress"] - sum(sorted(daily.values(), reverse=True)[:3]), 6),
        halted=any(r["halted"] for r in rows),
    )
    return m


def _path(seg, i, f, side, key, kind, fees, multiplier):
    p = prepare(
        resonance.position(f, side, RULES[key][0], seg[i]["open"], kind),
        key,
        f,
        fees,
        multiplier,
    )
    for j in range(i, len(seg)):
        bar = seg[j]
        if bar["volume"]:
            hit = resonance.touch(p, bar)
            if hit:
                price, reason = hit
                # A target crossed at the open exits before the candle's low/high.
                if reason == "到期平仓" or (
                    reason == "目标止盈" and (bar["open"] - p["target"]) * p["sign"] < 0
                ):
                    observe(p, bar["low" if side == "long" else "high"])
                return unit_trade(p, price, bar["time"], reason, fees)
            observe(p, bar["low" if side == "long" else "high"])
        elif bar["time"] >= p["due"]:
            break
        resonance.ratchet(p, bar, seg[j - 1]["close"])
    raise ValueError("持仓到期无有效成交，无法核实风险")


def tapes(bars, days, fees, multiplier, keys):
    if (
        not days
        or days != twoday.sessions("CFFEX", days[-1], len(days))
        or len(bars) != 240 * len(days)
    ):
        raise ValueError("风控回测需连续完整交易日")
    sentinel_review._window(bars, days, days[-1] + " 15:00:00")
    data = {s: {key: [] for key in keys[s]} for s in SIDES}
    for seg in intraday._segments(bars):
        for i in range(60, len(seg) - 14, 5):
            f = features(seg[:i])
            if not f or not seg[i]["volume"]:
                continue
            for side in SIDES:
                paths = {}
                for key, rows in data[side].items():
                    base = RULES[key][0]
                    kind = resonance.decision(f, side, base)
                    if not kind:
                        continue
                    # For a fixed signal, risk profile and horizon, the
                    # execution path is identical across entry filters.
                    signature = resonance.RULES[base][-2:]
                    if signature not in paths:
                        paths[signature] = _path(
                            seg, i, f, side, key, kind, fees, multiplier
                        )
                    rows.append(
                        dict(paths[signature], rule=key, filtered=not allowed(f, key))
                    )
    return data


def replay(tape, days, account, *, fixed=False, unscreened=False):
    rows = []
    next_entry = ""
    filtered = skipped = 0
    for unit in regime._slice(tape, days):
        if unit["time"] < next_entry:
            continue
        if unit["filtered"] and not unscreened:
            filtered += 1
            continue
        lots = 1 if fixed else size(account, unit)
        if not lots:
            skipped += 1
            continue
        rows.append(post(account, unit, lots))
        next_entry = unit["exitTime"]
    return rows, metrics(rows, filtered, skipped)


def select(options, days):
    scores = {}
    stats = {}
    for key, tape in options.items():
        rows, m = replay(tape, days, book())
        lower = regime._rank(rows)
        if lower is None or m["halted"]:
            continue
        # Penalize clustered daily stress returns and full drawdown,
        # then compare over the same number of trading days.
        scores[key] = round((lower * len(rows) - m["drawdown"]) / len(days), 6)
        stats[key] = m
    if not scores:
        raise ValueError("风控训练方向无合格候选（60 笔、30 日、未触发回撤停机）")
    key = max(scores, key=scores.get)
    return key, stats[key], scores


def walk(bars, days, fees, symbol, *, trace=None):
    if len(days) < 700 or days != dates(twoday.next_date("CFFEX", days[-1]))[:-2]:
        raise ValueError("须覆盖最近三个自然年的全部开发交易日")
    fees = regime.validate_fees(fees)
    mult = MULTIPLIERS[symbol]
    paths = tapes(bars, days, fees, mult, {s: RULES for s in SIDES})
    bounds = [TRAIN + i * (len(days) - TRAIN) // FOLDS for i in range(FOLDS + 1)]
    result = {
        "version": VERSION,
        "fees": fees,
        "symbol": symbol,
        "capital": CAPITAL,
        "multiplier": mult,
        "limitPct": LIMIT * 100,
        "trainDays": TRAIN,
        "foldDays": bounds[1] - TRAIN,
        "start": days[0],
        "end": days[-1],
        "developmentDays": len(days),
    }
    for side, options in paths.items():
        folds = []
        account = book()
        rolled = []
        filtered = skipped = 0
        controls = {"oneLot": [], "unfiltered": []}
        for i, (start, end) in enumerate(pairwise(bounds), 1):
            training = days[start - TRAIN : start]
            test = days[start:end]
            key, train, _ = select(options, training)
            rows, m = replay(options[key], test, account)
            if trace is not None:
                trace.append((side, i, rows))
            for name, control in controls.items():
                # Same fitted rules, uncapped single-lot paper benchmark,
                # with and without the market screen. Never used in selection.
                control.extend(
                    replay(
                        options[key],
                        test,
                        book(),
                        fixed=True,
                        unscreened=name == "unfiltered",
                    )[0]
                )
            filtered += m["filtered"]
            skipped += m["skipped"]
            rolled.extend(rows)
            error = ""
            if m["samples"] < 10:
                error = "不足 10 笔"
            elif m["stress"] <= 0:
                error = "压力成本后未盈利"
            folds.append(
                {
                    "trainStart": training[0],
                    "trainEnd": training[-1],
                    "start": test[0],
                    "end": test[-1],
                    "label": describe(key),
                    "rule": key,
                    "train": train,
                    "stats": m,
                    "error": error,
                }
            )
        key, train, scores = select(options, days[-TRAIN:])
        result[side] = dict(
            rule=key,
            label=describe(key),
            horizon=resonance.RULES[RULES[key][0]][-1],
            scores=scores,
            train=train,
            folds=folds,
            roll=metrics(rolled, filtered, skipped),
            positive=sum(f["stats"]["net"] > 0 for f in folds),
            stressPositive=sum(not f["error"] for f in folds),
            closingBook=account,
            **{name: metrics(ctrl) for name, ctrl in controls.items()},
        )
    return result


def failures(policy, test, daily):
    reasons = []
    for label, m, n in (
        ("最终训练", policy["train"], 60),
        ("滚动合计", policy["roll"], 120),
        ("两日留出", test, 6),
    ):
        if m["samples"] < n:
            reasons.append(f"{label}不足 {n} 笔")
        if m["stress"] <= 0:
            reasons.append(label + "压力成本后未盈利")
        if m["halted"] or m["ddPct"] >= 100 * LIMIT or m["net"] < m["drawdown"]:
            reasons.append(label + "回撤达限或净利未覆盖回撤")
    if len(policy["folds"]) != FOLDS or policy["stressPositive"] < 6:
        reasons.append("压力净赚且至少 10 笔的窗口不足 6 轮")
    if any(f["stats"]["samples"] < 10 for f in policy["folds"]):
        reasons.append("存在不足 10 笔的窗口")
    if policy["roll"]["exBest3"] <= 0:
        reasons.append("去掉最佳三天后滚动压力净利非正")
    if any(d["stress"] <= 0 for d in daily):
        reasons.append("留出两天未逐日实现压力净盈利")
    return reasons


def validate(frozen, bars, days):
    if len(days) != 2 or [frozen["end"], *days] != twoday.sessions(
        "CFFEX", days[-1], 3
    ):
        raise ValueError("风控留出必须是冻结日之后紧邻的两个交易日")
    keys = {s: [frozen[s]["rule"]] for s in SIDES}
    paths = tapes(bars, days, frozen["fees"], frozen["multiplier"], keys)
    result = dict(frozen, through=days[-1], testDates=days)
    for side in SIDES:
        policy = frozen[side]
        tape = paths[side][policy["rule"]]
        # Independent two-day test, plus continuation with no reset of
        # development capital, streaks, drawdown or existing suspension.
        rows, m = replay(tape, days, book())
        _, carry = replay(tape, days, policy["closingBook"].copy())
        daily = [metrics(regime._slice(rows, [d])) for d in days]
        reasons = failures(policy, m, daily)
        if (
            carry["samples"] < 6
            or carry["stress"] <= 0
            or carry["halted"]
            or policy["closingBook"]["halted"]
        ):
            reasons.append("沿用滚动账户的两日复核未通过")
        result[side] = dict(
            policy,
            test=m,
            days=daily,
            trades=rows,
            carry=carry,
            passed=not reasons,
            reasons=reasons,
        )
    return result
