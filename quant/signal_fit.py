"""Chronological signal filtering for the existing five-minute forecast.

Decisions depend only on an already closed prefix. Selection receives only
the first block. Neither subsequent block ranks or replaces the winner.
"""

from collections import defaultdict
from math import isfinite, sqrt
from statistics import fmean, stdev

from . import intraday, sentinel_review, twoday
from .learning_data import LENGTH, TRAIN

VERSION = "screen-1"
STRESS = 0.4
RULES = {
    "strong60": "绝对得分至少 60",
    "strong75": "绝对得分至少 75",
    "strong85": "绝对得分至少 85",
    "moderate": "绝对得分 50 至 60",
    "range": "区间内跟随",
    "break": "同向突破",
    "volume": "同向放量",
    "position": "同向增仓",
    "quiet": "量比未确认且未突破",
    "confirmed": "同向增仓或放量",
    "supported": "均线与均价同向且有量仓确认",
    "range_position": "区间内同向增仓",
    "break_volume": "突破伴随同向放量",
    "range_volume": "区间内同向放量",
    "break_position": "突破伴随同向增仓",
}


def matches(key, analysis):
    if analysis["side"] not in ("long", "short") or key not in RULES:
        return False
    sign = 1 if analysis["side"] == "long" else -1
    strength = abs(analysis["score"])
    ma, vwap, breach, volume, interest = [
        f["points"] * sign for f in analysis["factors"]
    ]
    return {
        "strong60": strength >= 60,
        "strong75": strength >= 75,
        "strong85": strength >= 85,
        "moderate": 50 <= strength <= 60,
        "range": breach == 0,
        "break": breach > 0,
        "volume": volume > 0,
        "position": interest > 0,
        "quiet": volume == 0 and breach == 0,
        "confirmed": volume > 0 or interest > 0,
        "supported": ma > 0 and vwap > 0 and (volume > 0 or interest > 0),
        "range_position": breach == 0 and interest > 0,
        "break_volume": breach > 0 and volume > 0,
        "range_volume": breach == 0 and volume > 0,
        "break_position": breach > 0 and interest > 0,
    }[key]


def outcomes(bars, cost):
    """Keep the original replay's grid, priced entry, exit and zero-volume rule."""
    if type(cost) not in (int, float) or not isfinite(cost) or cost < 0:
        raise ValueError("单次往返成本须为非负点数")
    samples = []
    for seg in intraday._segments(bars):
        horizon = intraday.HORIZON
        for end in range(intraday.WARMUP, len(seg) - horizon + 1, horizon):
            signal = intraday._score(seg[:end])
            side = signal["side"]
            entry, last = seg[end], seg[end + horizon - 1]
            if side == "flat" or not entry["volume"] or not last["volume"]:
                continue
            gross = (last["close"] - entry["open"]) * (1 if side == "long" else -1)
            samples.append(
                {
                    "time": seg[end - 1]["time"],
                    "side": side,
                    "signal": signal,
                    "entry": entry["open"],
                    "exit": last["close"],
                    "gross": round(gross, 8),
                    "net": round(gross - cost, 8),
                }
            )
    return samples


def _stats(rows):
    peak = total = drawdown = 0
    for r in rows:
        total += r["net"]
        peak = max(total, peak)
        drawdown = max(drawdown, peak - total)
    return {
        "samples": len(rows),
        "wins": sum(r["net"] > 0 for r in rows),
        "correct": sum(r["gross"] > 0 for r in rows),
        "flat": sum(r["gross"] == 0 for r in rows),
        "wrong": sum(r["gross"] < 0 for r in rows),
        "gross": round(sum(r["gross"] for r in rows), 8),
        "net": round(total, 8),
        "stress": round(total - STRESS * len(rows), 8),
        "drawdown": round(drawdown, 8),
    }


def stats(rows):
    return {
        **_stats(rows),
        **{s: _stats([r for r in rows if r["side"] == s]) for s in ("long", "short")},
    }


def _kept(rows, key):
    return [r for r in rows if matches(key, r["signal"])]


def select(training, dates, cost):
    """Per-day stressed mean less one standard error. Idle days count as zero."""
    if (
        len(dates) != TRAIN
        or dates != twoday.sessions("CFFEX", dates[-1], TRAIN)
        or len(training) != TRAIN * 240
        or [b["time"][:10] for b in training[::240]] != dates
        or training[-1]["time"][:10] != dates[-1]
    ):
        raise ValueError("训练区间不完整")
    sentinel_review._window(training, dates, dates[-1] + " 15:00:00")
    rows = outcomes(training, cost)
    scores = {}
    for key in RULES:
        subset = _kept(rows, key)
        daily = defaultdict(float)
        for r in subset:
            daily[r["time"][:10]] += r["net"] - STRESS
        if (
            len(subset) < 100
            or len(daily) < TRAIN // 2
            or min(sum(r["side"] == s for r in subset) for s in ("long", "short")) < 20
        ):
            continue
        daily_returns = [daily[d] for d in dates]
        score = fmean(daily_returns) - stdev(daily_returns) / sqrt(TRAIN)
        scores[key] = round(score, 8)
    if not scores:
        raise ValueError("训练信号不足，无法可靠比较规则")
    key = max(scores, key=scores.get)
    return {
        "rule": key,
        "label": RULES[key],
        "version": VERSION,
        "scores": scores,
        "candidates": len(RULES),
        "train": _stage(dates, rows, key),
    }


def _stage(dates, rows, key):
    return {
        "start": dates[0],
        "end": dates[-1],
        "days": len(dates),
        "before": stats(rows),
        "after": stats(_kept(rows, key)),
    }


def _pass(stage, min_samples, name):
    before, after = stage["before"], stage["after"]
    if after["samples"] < min_samples:
        return f"{name}仅 {after['samples']} 笔，至少需要 {min_samples} 笔"
    if after["stress"] <= 0:
        return f"{name}额外扣费后未盈利"
    if after["net"] <= before["net"] or after["drawdown"] > before["drawdown"]:
        return f"{name}净点数未提升或回撤加深"
    if any(
        after[k] * before["samples"] <= before[k] * after["samples"]
        for k in ("correct", "wins")
    ):
        return f"{name}方向准确率或净胜率未提升"
    return ""


def validate(frozen, check_bars, test_bars, dates, cost):
    """One holdout attempt. Failed candidates remain research records."""
    if (
        len(dates) != LENGTH
        or dates != twoday.sessions("CFFEX", dates[-1], LENGTH)
        or frozen["train"]["end"] != dates[TRAIN - 1]
        or len(check_bars) != (LENGTH - TRAIN - 2) * 240
        or len(test_bars) != 480
        or [b["time"][:10] for b in (check_bars + test_bars)[::240]] != dates[TRAIN:]
    ):
        raise ValueError("后段或留出窗口不完整")
    sentinel_review._window(check_bars, dates[TRAIN:-2], dates[-3] + " 15:00:00")
    sentinel_review._window(test_bars, dates[-2:], dates[-1] + " 15:00:00")
    key = frozen["rule"]
    train = frozen["train"]
    check = _stage(dates[TRAIN:-2], outcomes(check_bars, cost), key)
    test_rows = outcomes(test_bars, cost)
    test = _stage(dates[-2:], test_rows, key)
    reasons = [
        r
        for r in (
            _pass(train, 100, "训练段"),
            _pass(check, 24, "后段验证"),
            _pass(test, 6, "两日留出"),
        )
        if r
    ]
    # Independently flag recurring weakness. It can silence a direction
    # but never reverse a trade or turn an unsuccessful filter into a winner.
    blocked = [
        side
        for side in ("long", "short")
        if all(
            st["before"][side]["samples"] >= n and st["before"][side]["net"] < 0
            for st, n in ((train, 50), (check, 15), (test, 8))
        )
    ]
    breakdown = {}
    for side in ("long", "short"):
        rows = [r for r in test_rows if r["side"] == side]
        worst = min(rows, key=lambda r: r["net"], default=None)
        breakdown[side] = {
            "am": _stats([r for r in rows if r["time"][11:13] < "12"]),
            "pm": _stats([r for r in rows if r["time"][11:13] > "12"]),
            "worst": {k: worst[k] for k in ("time", "entry", "exit", "net")}
            | {"score": worst["signal"]["score"], "factors": worst["signal"]["factors"]}
            if worst
            else None,
        }
    return {
        **frozen,
        "check": check,
        "test": test,
        "accepted": not reasons,
        "reasons": reasons,
        "blocked": blocked,
        "breakdown": breakdown,
    }
