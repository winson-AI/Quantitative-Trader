"""Causal 15/30/60-minute confluence, volatility-based exits and walk-forward tests.

Strategies never carry across a break. Each direction has an independent,
non-overlapping simulation. All risk levels in force for a bar were decided
before observing its high and low.
"""

from datetime import datetime, timedelta
from itertools import product
from math import sqrt

from . import intraday, regime, sentinel_review, twoday

TRAIN = 120
FOLD = 20
FOLDS = 6
DEVELOP = TRAIN + FOLD * FOLDS
LENGTH = DEVELOP + 2
VERSION = "resonance-1"
WINDOWS = (15, 30, 60)
SIDES = regime.SIDES
# Mode, agreeing horizons, minimum move in ATR * sqrt(minutes), risk profile, time cap.
RULES = {
    f"{mode}-{votes}-{strength}-{risk}-{minutes}": (
        mode,
        votes,
        strength / 100,
        risk,
        minutes,
    )
    for mode, votes, strength, risk, minutes in product(
        ("trend", "fade"), (2, 3), (15, 35), (1, 2), WINDOWS
    )
}
PROFILES = {1: (1.8, 3.2, 1.5), 2: (2.8, 5.0, 2.2)}


def describe(key):
    mode, votes, strength, risk, horizon = RULES[key]
    loss, goal, trail = PROFILES[risk]
    return (
        ("回调顺势" if mode == "trend" else "过度偏离反转")
        + f" · {votes}/3 同向 · 强度 {strength:g} · 止损/目标/跟踪 {loss:g}/{goal:g}/{trail:g} ATR · 最长 {horizon} 分钟"
    )


def features(segment):
    if len(segment) < 60 or not segment[-1]["volume"]:
        return None
    b = segment[-1]
    closes = [r["close"] for r in segment[-15:]]
    ranges = [
        max(r["high"], a["close"]) - min(r["low"], a["close"])
        for a, r in zip(segment[-15:-1], segment[-14:], strict=True)
    ]
    atr = max(0.2, sum(ranges) / 14)
    points = [round(b["close"] - segment[-n]["open"], 8) for n in WINDOWS]
    return {
        "time": b["time"],
        "atr": atr,
        "ranges": ranges,
        "points": points,
        "moves": [x / (atr * sqrt(n)) for x, n in zip(points, WINDOWS, strict=True)],
        "turn": (closes[-1] - closes[-2]) / atr,
        "pullLong": (max(closes[-7:-1]) - closes[-2]) / atr,
        "pullShort": (closes[-2] - min(closes[-7:-1])) / atr,
        "offset": (b["close"] - sum(closes) / 15) / atr,
    }


def decision(f, side, key):
    if not f:
        return None
    if side not in SIDES:
        raise ValueError("方向无效")
    mode, votes, strength, _, _ = RULES[key]
    sign = 1 if side == "long" else -1
    if not 0.1 <= sign * f["turn"] <= 1.5:
        return None
    bias = sign if mode == "trend" else -sign
    agree = sum(m * bias >= strength for m in f["moves"])
    if agree < votes or f["moves"][-1] * bias < strength:
        return None
    if mode == "fade":
        if sign * f["offset"] <= -0.25:
            return "共振反转"
    elif f["pullLong" if sign > 0 else "pullShort"] >= 0.6 and abs(f["offset"]) <= 1.5:
        return "共振回调"
    return None


def _tick(p):
    return round(p * 5) / 5


def position(f, side, key, entry, kind):
    risk, minutes = RULES[key][-2:]
    loss, goal, trail = PROFILES[risk]
    sign = 1 if side == "long" else -1
    at = datetime.fromisoformat(f["time"])
    end = at.replace(
        hour=11 if at.hour < 12 else 15, minute=30 if at.hour < 12 else 0, second=0
    )
    stop = _tick(entry - sign * loss * f["atr"])
    target = _tick(entry + sign * goal * f["atr"])
    return {
        "time": f["time"],
        "side": side,
        "entry": entry,
        "kind": kind,
        "rule": key,
        "initialStop": stop,
        "initialTarget": target,
        "stop": stop,
        "target": target,
        "sign": sign,
        "atr": f["atr"],
        "trail": trail,
        "peak": 0.0,
        "ranges": list(f["ranges"]),
        "due": min(end, at + timedelta(minutes=minutes)).isoformat(" "),
    }


def touch(p, bar):
    """Use the adverse exit if both levels are touched inside one candle."""
    sign = p["sign"]
    low, high = (bar["low"], bar["high"]) if sign > 0 else (-bar["high"], -bar["low"])
    if bar["open"] * sign <= p["stop"] * sign:
        return bar["open"], "跳空止损"
    if bar["open"] * sign >= p["target"] * sign:
        return p["target"], "目标止盈"
    if low <= p["stop"] * sign:
        return p["stop"], "跟踪止盈" if sign * (p["stop"] - p["entry"]) > 0 else "止损"
    if high >= p["target"] * sign:
        return p["target"], "目标止盈"
    if bar["time"] >= p["due"]:
        return bar["close"], "到期平仓"
    return None


def ratchet(p, bar, prior):
    """Only change levels for the next observation. Never widen risk."""
    ranges = p["ranges"]
    ranges.pop(0)
    ranges.append(max(bar["high"], prior) - min(bar["low"], prior))
    atr = max(0.2, sum(ranges) / len(ranges))
    sign = p["sign"]
    entry = p["entry"] * sign
    best = bar["high"] if sign > 0 else -bar["low"]
    p["peak"] = max(p["peak"], best - entry)
    loss, goal, _ = PROFILES[RULES[p["rule"]][-2]]
    line = entry - loss * atr
    if p["peak"] >= p["atr"] * p["trail"]:
        line = max(line, entry + p["peak"] - p["trail"] * atr)
    # A stop tightened at the close must remain below the observed close
    # in signed coordinates. Any reversal afterwards is an actual future bar.
    p["stop"] = sign * _tick(
        max(sign * p["stop"], min(line, bar["close"] * sign - 0.2))
    )
    p["target"] = sign * _tick(
        min(sign * p["target"], max(entry + goal * atr, bar["close"] * sign + 0.2))
    )


def settle(p, price, stamp, reason, fees):
    row = regime.trade(p["side"], p["entry"], price, p["time"], p["kind"], fees)
    row.update(
        {
            k: p[k]
            for k in ("initialStop", "initialTarget", "stop", "target", "rule", "due")
        }
    )
    return dict(row, exitTime=stamp, exitReason=reason)


def _simulate(seg, signals, side, key, fees):
    next_entry = 0
    for i, f in signals:
        if i < next_entry:
            continue
        kind = decision(f, side, key)
        if not kind or not seg[i]["volume"]:
            continue
        p = position(f, side, key, seg[i]["open"], kind)
        for j in range(i, len(seg)):
            bar = seg[j]
            if not bar["volume"] and bar["time"] >= p["due"]:
                raise ValueError("持仓到期无有效成交，无法验证日内退出")
            if bar["volume"] and (exit_order := touch(p, bar)):
                price, reason = exit_order
                yield settle(p, price, bar["time"], reason, fees)
                next_entry = j + 1
                break
            ratchet(p, bar, seg[j - 1]["close"])
        else:
            raise ValueError("持仓到期无有效成交，无法验证日内退出")


def tapes(bars, dates, fees, keys):
    """Generate each policy's chronological fills once, then slice by trading day."""
    if (
        not dates
        or dates != twoday.sessions("CFFEX", dates[-1], len(dates))
        or len(bars) != 240 * len(dates)
    ):
        raise ValueError("多周期交易日不连续")
    sentinel_review._window(bars, dates, dates[-1] + " 15:00:00")
    segments = intraday._segments(bars)
    results = {side: {key: [] for key in keys[side]} for side in SIDES}
    control = {side: [] for side in SIDES}
    for seg in segments:
        # Never use the future availability of an exit to choose an entry.
        signals = [(i, features(seg[:i])) for i in range(60, len(seg) - 14, 5)]
        for side in SIDES:
            for key, rows in results[side].items():
                rows.extend(_simulate(seg, signals, side, key, fees))
        for i in range(20, len(seg) - 4, 5):
            side = intraday._score(seg[:i])["side"]
            if side == "flat" or not seg[i]["volume"] or not seg[i + 4]["volume"]:
                continue
            control[side].append(
                regime.trade(
                    side,
                    seg[i]["open"],
                    seg[i + 4]["close"],
                    seg[i - 1]["time"],
                    "原始5分钟",
                    fees,
                )
            )
    return results, control


def walk(bars, dates, fees):
    if len(dates) != DEVELOP:
        raise ValueError("多周期训练需完整 240 个交易日")
    fees = regime.validate_fees(fees)
    results, base = tapes(bars, dates, fees, {s: RULES for s in SIDES})
    frozen = {
        "version": VERSION,
        "fees": fees,
        "start": dates[0],
        "end": dates[-1],
        "trainDays": TRAIN,
        "foldDays": FOLD,
    }
    for side in SIDES:
        choices = results[side]
        folds = []
        rolled = []
        for i in range(0, DEVELOP - TRAIN, FOLD):
            prefix = dates[i : i + TRAIN]
            forward = dates[i + TRAIN : i + TRAIN + FOLD]
            key, _ = regime._select(choices, prefix)
            rows = regime._slice(choices[key], forward)
            rolled.extend(rows)
            stat = regime.metrics(rows)
            ref = regime.metrics(regime._slice(base[side], forward))
            folds.append(
                {
                    "start": forward[0],
                    "end": forward[-1],
                    "trainStart": prefix[0],
                    "trainEnd": prefix[-1],
                    "label": describe(key),
                    "rule": key,
                    "stats": stat,
                    "baseline": ref,
                    "error": regime.failure(stat, ref, 12),
                }
            )
        last = dates[-TRAIN:]
        key, scores = regime._select(choices, last)
        frozen[side] = {
            "rule": key,
            "label": describe(key),
            "horizon": RULES[key][-1],
            "scores": scores,
            "train": regime.metrics(regime._slice(choices[key], last)),
            "trainBaseline": regime.metrics(regime._slice(base[side], last)),
            "positive": sum(f["stats"]["net"] > 0 for f in folds),
            "folds": folds,
            "roll": regime.metrics(rolled),
            "rollBaseline": regime.metrics(regime._slice(base[side], dates[TRAIN:])),
        }
    return frozen


def validate(frozen, bars, dates):
    if len(dates) != 2 or [frozen["end"], *dates] != twoday.sessions(
        "CFFEX", dates[-1], 3
    ):
        raise ValueError("多周期留出日期重叠或不连续")
    results, base = tapes(
        bars, dates, frozen["fees"], {s: [frozen[s]["rule"]] for s in SIDES}
    )
    output = {**frozen, "through": dates[-1], "testDates": dates}
    for side in SIDES:
        model = frozen[side]
        rows = results[side][model["rule"]]
        metrics = regime.metrics(rows)
        control = regime.metrics(base[side])
        daily = [regime.metrics(regime._slice(rows, [d])) for d in dates]
        reasons = []
        for label, stats, ref, n in (
            ("最终训练", model["train"], model["trainBaseline"], 60),
            ("滚动合计", model["roll"], model["rollBaseline"], 60),
            ("两日留出", metrics, control, 6),
        ):
            if msg := regime.failure(stats, ref, n):
                reasons.append(label + msg)
        bad = sum(bool(f["error"]) for f in model["folds"])
        if bad or len(model["folds"]) != FOLDS:
            reasons.append(f"{bad} 个滚动窗口未通过")
        if any(d["net"] <= 0 for d in daily):
            reasons.append("留出两天未逐日盈利")
        output[side] = {
            **model,
            "passed": not reasons,
            "reasons": reasons,
            "test": metrics,
            "baseline": control,
            "days": daily,
            "trades": rows,
        }
    return output
