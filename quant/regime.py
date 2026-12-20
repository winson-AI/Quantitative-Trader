"""Walk-forward, five-minute directional models using closed intraday bars.

All decisions use prefixes only. The two final days are opened by the
caller after saving a selection fit to earlier data. No account access.
"""

from collections import Counter, defaultdict
from itertools import pairwise, product
from math import isfinite, sqrt
from statistics import fmean, pstdev, stdev

from . import intraday, sentinel_review, twoday

TRAIN = 60
FOLD = 12
FOLDS = 5
DEVELOP = TRAIN + FOLDS * FOLD
LENGTH = DEVELOP + 2
VERSION = "regime-1"
SIDES = ("long", "short")
# Example BO CI Futures commission per 10,000 of traded value. Slippage is
# adverse ticks per fill. Not a claim about the user's commission tier.
DEFAULT = {"open": 0.92, "close": 2.99, "tick": 0.2, "slip": 1}
RULES = {
    f"{eff}-{dip}-{z}-{wick}": (eff / 100, dip / 10, z / 10, wick / 10)
    for eff, dip, z, wick in product((25, 35, 45), (4, 8), (8, 13), (1, 4))
}


def validate_fees(fees):
    if (
        not isinstance(fees, dict)
        or fees.keys() != DEFAULT.keys()
        or any(
            type(x) not in (float, int) or not isfinite(x) or not 0 < x <= 100
            for x in fees.values()
        )
        or fees["tick"] != 0.2
        or int(fees["slip"]) != fees["slip"]
    ):
        raise ValueError("手续费率必须为正，最小变动固定为 0.2，单边滑点至少 1 跳")
    return dict(fees)


def describe(key):
    eff, dip, z, wick = RULES[key]
    return f"趋势效率 ≥ {eff:.0%} · 回撤 {dip:g} ATR · 震荡 {z:g}σ · 越界 {wick:g} ATR"


def features(segment):
    """Use the penultimate close for trend/range; the last bar confirms a turn."""
    if len(segment) < 20 or not segment[-1]["volume"]:
        return None
    prev = segment[-2]
    bar = segment[-1]
    prior = segment[-17:-1]
    trail = [b["close"] for b in prior]
    delta = trail[-1] - trail[0]
    path = sum(abs(b - a) for a, b in pairwise(trail))
    er = abs(delta) / path if path else 0.0
    atr = max(
        0.2,
        fmean(
            max(b["high"], a["close"]) - min(b["low"], a["close"])
            for a, b in pairwise(prior)
        ),
    )
    change = bar["close"] - prev["close"]
    sign = 1 if change > 0 else -1 if change < 0 else 0
    band = trail[-15:]
    # Earlier channel excludes BOTH the possible breach and confirmation bar.
    channel = segment[-17:-2]
    lower = min(b["low"] for b in channel)
    upper = max(b["high"] for b in channel)
    low = min(prev["low"], bar["low"])
    high = max(prev["high"], bar["high"])
    inside = lower <= bar["close"] <= upper
    # Opposite-side excursions on the same bar are ambiguous without ticks.
    extreme = lower - low if sign > 0 else high - upper
    if not inside or (low < lower and high > upper):
        extreme = 0.0
    retrace = (
        max(trail[-6:]) - prev["close"] if sign > 0 else prev["close"] - min(trail[-6:])
    )
    return {
        "eff": er,
        "delta": delta / atr,
        "sign": sign,
        "dip": retrace / atr,
        "wick": extreme / atr,
        "turn": abs(change) / atr,
        "stretch": sign * (fmean(band) - prev["close"]) / max(pstdev(band), 0.2),
        "distance": sign * (bar["close"] - fmean(band)) / atr,
    }


def market(f, key):
    if not f:
        return "等待连续分钟线"
    eff = RULES[key][0]
    if f["eff"] < eff or abs(f["delta"]) < 1:
        return "震荡"
    return "上升趋势" if f["delta"] > 0 else "下降趋势"


def decision(f, side, key):
    """Return a trade family or None. No old score or original side is required."""
    if side not in SIDES:
        raise ValueError("方向无效")
    sign = 1 if side == "long" else -1
    if not f or f["sign"] != sign or not 0.1 <= f["turn"] <= 1.6:
        return None
    eff, dip, z, wick = RULES[key]
    if f["wick"] >= wick:
        return "假突破反转"
    if f["eff"] >= eff and abs(f["delta"]) >= 1:
        if f["delta"] * sign > 0 and f["dip"] >= dip and -0.5 <= f["distance"] <= 2:
            return "趋势回调"
    elif f["stretch"] >= z and f["distance"] <= 0.25:
        return "震荡反转"
    return None


def trade(side, entry, exit_price, time, kind, fees):
    """Costs in index points. Apply fees on adverse fills, not on the midpoint."""
    validate_fees(fees)
    if side not in SIDES or any(
        type(x) not in (int, float) or not isfinite(x) or x <= 0
        for x in (entry, exit_price)
    ):
        raise ValueError("方向或价格无效")
    sign = 1 if side == "long" else -1
    gross = round(sign * (exit_price - entry), 8)
    slip = fees["tick"] * fees["slip"]

    def fee(offset):
        return (
            (entry + sign * offset) * fees["open"]
            + (exit_price - sign * offset) * fees["close"]
        ) / 10000

    expense = round(fee(slip), 8)
    stressed = slip + fees["tick"]
    return {
        "time": time,
        "side": side,
        "kind": kind,
        "entry": entry,
        "exit": exit_price,
        "gross": gross,
        "fees": expense,
        "slippage": round(2 * slip, 8),
        "net": round(gross - expense - 2 * slip, 8),
        "stress": round(gross - fee(stressed) - 2 * stressed, 8),
    }


def metrics(rows):
    n = len(rows)
    total = peak = dd = 0.0
    for row in rows:
        total += row["net"]
        peak = max(peak, total)
        dd = max(dd, peak - total)
    return {
        "samples": n,
        "wins": sum(r["net"] > 0 for r in rows),
        "correct": sum(r["gross"] > 0 for r in rows),
        **{
            field: round(sum(r[field] for r in rows), 8)
            for field in ("gross", "fees", "slippage", "net", "stress")
        },
        "mean": round(total / n, 8) if n else 0.0,
        "drawdown": round(dd, 8),
        "types": dict(Counter(r["kind"] for r in rows)),
    }


def observations(bars, dates):
    if (
        not dates
        or dates != twoday.sessions("CFFEX", dates[-1], len(dates))
        or len(bars) != len(dates) * 240
    ):
        raise ValueError("滚动区间需要完整连续交易日")
    sentinel_review._window(bars, dates, dates[-1] + " 15:00:00")
    result = []
    for seg in intraday._segments(bars):
        for i in range(20, len(seg) - 4, 5):
            prefix = seg[:i]
            f = features(prefix)
            old = intraday._score(prefix)["side"]
            if not f or not seg[i]["volume"] or not seg[i + 4]["volume"]:
                continue
            result.append(
                (prefix[-1]["time"], f, old, seg[i]["open"], seg[i + 4]["close"])
            )
    return result


def _tapes(obs, side, fees, keys):
    by_key = {key: [] for key in keys}
    base = []
    for stamp, f, old, entry, last in obs:
        if old == side:
            base.append(trade(side, entry, last, stamp, "原始信号", fees))
        fills = {}
        for key, deals in by_key.items():
            kind = decision(f, side, key)
            if kind:
                if kind not in fills:
                    fills[kind] = trade(side, entry, last, stamp, kind, fees)
                deals.append(fills[kind])
    return base, by_key


def _slice(rows, dates):
    return [r for r in rows if dates[0] <= r["time"][:10] <= dates[-1]]


def _rank(rows):
    """Penalize uncertain per-trade returns by clustering residuals by day."""
    n = len(rows)
    if n < 60:
        return None
    mean = fmean(r["stress"] for r in rows)
    residuals = defaultdict(float)
    for r in rows:
        residuals[r["time"][:10]] += r["stress"] - mean
    if len(residuals) < 30:
        return None
    return round(mean - stdev(residuals.values()) * sqrt(len(residuals)) / n, 8)


def _select(tapes, dates):
    scores = {}
    for key, rows in tapes.items():
        score = _rank(_slice(rows, dates))
        if score is not None:
            scores[key] = score
    if not scores:
        raise ValueError("方向训练不足 60 笔或 30 个有信号交易日")
    return max(scores, key=scores.get), scores


def failure(stat, base, n):
    if stat["samples"] < n:
        return f"不足 {n} 笔"
    if stat["stress"] <= 0:
        return "压力成本后未盈利"
    if base["samples"] and stat["mean"] <= base["mean"]:
        return "每笔净点数未超过原策略"
    return ""


def walk(bars, dates, fees):
    """Fit each successive policy on a strict 60-day prefix with no test pair."""
    if len(dates) != DEVELOP:
        raise ValueError("滚动交易日数不足")
    fees = validate_fees(fees)
    tape = observations(bars, dates)
    result = {
        "version": VERSION,
        "fees": fees,
        "trainDays": TRAIN,
        "foldDays": FOLD,
        "start": dates[0],
        "end": dates[-1],
    }
    for side in SIDES:
        base, tapes = _tapes(tape, side, fees, RULES)
        folds = []
        rolled = []
        for start in range(0, DEVELOP - TRAIN, FOLD):
            training = dates[start : start + TRAIN]
            later = dates[start + TRAIN : start + TRAIN + FOLD]
            key, _ = _select(tapes, training)
            rows = _slice(tapes[key], later)
            rolled.extend(rows)
            stat = metrics(rows)
            control = metrics(_slice(base, later))
            folds.append(
                {
                    "trainStart": training[0],
                    "trainEnd": training[-1],
                    "start": later[0],
                    "end": later[-1],
                    "rule": key,
                    "label": describe(key),
                    "stats": stat,
                    "baseline": control,
                    "error": failure(stat, control, 12),
                }
            )
        final = dates[-TRAIN:]
        key, scores = _select(tapes, final)
        result[side] = {
            "rule": key,
            "label": describe(key),
            "scores": scores,
            "folds": folds,
            "positive": sum(f["stats"]["net"] > 0 for f in folds),
            "roll": metrics(rolled),
            "rollBaseline": metrics(_slice(base, dates[TRAIN:])),
            "train": metrics(_slice(tapes[key], final)),
            "trainBaseline": metrics(_slice(base, final)),
        }
    return result


def validate(frozen, bars, dates):
    """Evaluate exactly one locked model per side, without retuning."""
    if len(dates) != 2 or twoday.sessions("CFFEX", dates[-1], 3) != [
        frozen["end"],
        *dates,
    ]:
        raise ValueError("留出区间与训练日期重叠或不连续")
    obs = observations(bars, dates)
    results = {**frozen, "through": dates[-1], "testDates": dates}
    for side in SIDES:
        chosen = frozen[side]
        key = chosen["rule"]
        base, subset = _tapes(obs, side, frozen["fees"], [key])
        rows = subset[key]
        test = metrics(rows)
        baseline = metrics(base)
        daily = [metrics(_slice(rows, [day])) for day in dates]
        errors = []
        if msg := failure(chosen["train"], chosen["trainBaseline"], 60):
            errors.append("最终训练段" + msg)
        failed = sum(bool(f["error"]) for f in chosen["folds"])
        if failed:
            errors.append(f"{failed} 个滚动验证段未通过")
        if msg := failure(chosen["roll"], chosen["rollBaseline"], 60):
            errors.append("滚动合计" + msg)
        if msg := failure(test, baseline, 6):
            errors.append("两日留出" + msg)
        if any(d["net"] <= 0 for d in daily):
            errors.append("留出两天未逐日盈利")
        results[side] = {
            **chosen,
            "passed": not errors,
            "reasons": errors,
            "test": test,
            "baseline": baseline,
            "days": daily,
            "trades": rows,
        }
    return results
