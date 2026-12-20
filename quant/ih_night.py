"""IH late-session reversal, paper benchmarks and a separate causal strategy.

No rules are downloaded as code. Only the two published closing-price
benchmarks use the close at which the signal is first observable.
"""

from collections import defaultdict
from datetime import date, timedelta
from itertools import pairwise, product
from math import ceil, sqrt
from statistics import stdev

from . import ih_source, risk, sessions, swing, swing_cost, swing_data, twoday

VERSION = "ih-night-2"
TRAIN = 360
FOLDS = 8
INDEPENDENT = 240
CAPITAL, LIMIT = swing.CAPITAL, swing.LIMIT
MULTIPLIER = 300
SIDES = swing.SIDES
# Times in exchange-local minutes after the afternoon/morning open.
RULES = {
    f"{start}-{end}-{length}-{level}": (start, end, length, level / 100)
    for start, end, length, level in product(
        (95, 105, 114), (5, 30, 55), (15, 30), (0, 35)
    )
}
BENCH = ("original15", "original30")
ENTRY_TIMES = {f"14:{start - 60:02}:00" for start, _, _, _ in RULES.values()}


def dates(through):
    last = date.fromisoformat(through)
    try:
        start = last.replace(year=last.year - 5)
    except ValueError:
        start = last.replace(year=last.year - 5, day=28)
    out = []
    while start < last:
        start += timedelta(days=1)
        if start.year not in sessions._CHINA:
            raise ValueError("缺少五年交易日历")
        if sessions._is_session(start, sessions._CHINA):
            out.append(start.isoformat())
    if not out or out[-1] != through:
        raise ValueError("须截至已收盘交易日")
    return out


def describe(key):
    start, end, length, threshold = RULES[key]
    return f"14:{start - 60:02} → 次日 {9 + (30 + end) // 60:02}:{(30 + end) % 60:02} · {length} 分钟反转 · 强度 {threshold:g}"


def features(bars):
    f = risk.features(bars)
    if not f:
        return None
    f["returns"] = {
        n: round(bars[-1]["close"] - bars[-1 - n]["close"], 8) for n in (15, 30)
    }
    return f


def decision(f, side, key):
    start, _, length, threshold = RULES[key]
    if not f or f["time"][11:] != f"14:{start - 60:02}:00":
        return False
    direction = -1 if side == "long" else 1
    return direction * f["returns"][length] > threshold * f["atr"] * sqrt(length)


def position(f, side, key, entry, contract, fees, multiplier, gap95):
    minutes = RULES[key][1] + 30
    due = (
        swing.next_day(f["time"][:10]) + f" {9 + minutes // 60:02}:{minutes % 60:02}:00"
    )
    p = swing.bracket(
        f, side, key, entry, contract, fees, multiplier, due, 8 * f["atr"]
    )
    return _size(p, fees, gap95)


def _size(p, fees, gap95):
    # The first lot is retained for research even when the simulated risk
    # budget is below one contract. It cannot authorize a live notification.
    extreme = p["entry"] * (1 - p["sign"] * gap95)
    shock = -swing_cost.fill(p["side"], p["entry"], extreme, True, fees, MULTIPLIER)[
        "stress"
    ]
    budget = max(p["riskPerLot"], shock)
    capacity = int(CAPITAL * risk.RISK / budget)
    p.update(
        riskPerLot=budget,
        gap95=gap95,
        overBudget=p["overBudget"] or capacity < 1,
        dynamicLots=min(p["dynamicLots"], max(1, capacity)),
    )
    return p


def prior_gaps(history):
    """Same-month gap ratios available by the previous close, no forward lookup."""
    gaps = []
    for prev, today in pairwise(history):
        if today["day"] <= prev["expiry"]:
            bars = swing._series(today, prev["contract"])
            gaps.append(abs(bars[0]["open"] / prev["bars"][-1]["close"] - 1))
    return gaps[-60:]


def quantile(gaps):
    return sorted(gaps)[ceil(0.95 * len(gaps)) - 1] if gaps else 0.0


def _benchmark(f, side, key, code, bars, following, fees, gap95):
    """Published simple close-to-10:00 return, without protective exits."""
    entry = bars[-1]["close"]
    due = following[29]["time"]
    p = _size(
        swing.bracket(f, side, key, entry, code, fees, MULTIPLIER, due, 8 * f["atr"]),
        fees,
        gap95,
    )
    p.update(initialStop=None, stop=None, target=None)
    # The stop distance above is solely a budget for the separate 1–2 lot
    # counterfactual. The published gross return uses unit notional.
    for bar in following[:30]:
        if not bar["volume"]:
            continue
        for field in ("high", "low") if side == "long" else ("low", "high"):
            swing.mark(
                p,
                swing_cost.fill(side, entry, bar[field], True, fees, MULTIPLIER)["net"],
            )
    if not following[29]["volume"]:
        raise ValueError("次日十点无成交")
    return swing.settle(p, following[29]["close"], due, "原版十点退出", fees)


def _stress_marks(row, stressed):
    if (
        any(row[k] != stressed[k] for k in ("entry", "exit", "time", "exitTime"))
        or abs(row["stress"] - stressed["net"]) > 1e-5
    ):
        raise ValueError("压力成本必须保持入场与退出路径相同")
    row["stressMarks"] = {
        k: stressed[k] for k in ("best", "worst", "retrace", "retracePeak")
    }
    return row


def split(row, bars, following):
    sign = row["sign"]
    value = sign * MULTIPLIER
    close = bars[-1]["close"]
    opened = following[0]["open"]
    old = row["overnight"]
    row.update(
        beforeGross=round((close - row["entry"]) * value, 8) if old else 0.0,
        gapGross=round((opened - close) * value, 8) if old else 0.0,
        afterGross=round((row["exit"] - opened) * value, 8) if old else 0.0,
        earlyGross=0.0 if old else row["gross"],
        overnightClose=close if old else None,
        nextOpen=opened if old else None,
        simplePct=100 * sign * (row["exit"] / row["entry"] - 1),
    )
    return row


def tapes(history, fees, keys, *, prefix=()):
    days = [d["day"] for d in [*prefix, *history]]
    if not history or days != twoday.sessions("CFFEX", days[-1], len(days)):
        raise ValueError("五年隔夜样本不连续")
    paths = {s: {k: [] for k in [*keys[s], *BENCH]} for s in SIDES}
    stressed = dict(fees, slip=fees["slip"] + 1)
    previous = prefix[-1] if prefix else None
    gaps = prior_gaps(prefix)
    for today, following in pairwise(history):
        prev, previous = previous, today
        if not prev or today["day"] > prev["expiry"]:
            continue
        code = prev["contract"]
        if not code.startswith("IH") or swing_data.expiry(code) != prev["expiry"]:
            raise ValueError("上证 50 月份记录异常")
        bars = swing._series(today, code)
        gap95 = quantile(gaps)
        gaps.append(abs(bars[0]["open"] / prev["bars"][-1]["close"] - 1))
        gaps = gaps[-60:]
        if following["day"] > prev["expiry"]:
            continue
        nxt = swing._series(following, code)
        signals = {i: features(bars[i - 60 : i]) for i in (215, 225, 234, 240)}
        cache = {}
        for side, choices in paths.items():
            for key, rows in choices.items():
                if key in BENCH:
                    f = signals[240]
                    if (
                        not f
                        or f["returns"][int(key[-2:])] * (-1 if side == "long" else 1)
                        <= 0
                    ):
                        continue
                    row = _stress_marks(
                        _benchmark(f, side, key, code, bars, nxt, fees, gap95),
                        _benchmark(f, side, key, code, bars, nxt, stressed, gap95),
                    )
                else:
                    start, end, _, _ = RULES[key]
                    idx = start + 120
                    f = signals[idx]
                    if not decision(f, side, key) or not bars[idx]["volume"]:
                        continue
                    tag = (side, start, end)
                    if tag not in cache:
                        p = position(
                            f,
                            side,
                            key,
                            bars[idx]["open"],
                            code,
                            fees,
                            MULTIPLIER,
                            gap95,
                        )
                        blocks = [bars[idx:], nxt[:end]]
                        cache[tag] = _stress_marks(
                            swing._path(dict(p), blocks, fees),
                            swing._path(dict(p), blocks, stressed),
                        )
                    row = dict(cache[tag], rule=key)
                row["priorDay"] = prev["day"]
                rows.append(split(row, bars, nxt))
    return paths


def sized(row):
    lots = row["dynamicLots"]
    out = swing.scale(row, lots)
    if lots != 1:
        out["stressMarks"] = {k: v * lots for k, v in row["stressMarks"].items()}
        for k in ("beforeGross", "gapGross", "afterGross", "earlyGross"):
            out[k] = row[k] * lots
    return out


def _stress_path(row):
    return dict(row, net=row["stress"], **row["stressMarks"])


def stress_metrics(rows):
    """Full and trimmed stressed equity, also for live observations."""
    daily = defaultdict(float)
    for r in rows:
        daily[r["exitTime"][:10]] += r["stress"]
    top = sorted(daily, key=lambda d: (-daily[d], d))[:3]
    keep = [r for r in rows if r["exitTime"][:10] not in top]
    # Retain all losses on the removed dates when forming each day's net,
    # then remove each whole day from the equity path.
    full = swing.metrics([_stress_path(r) for r in rows])
    trimmed = swing.metrics([_stress_path(r) for r in keep])
    return {
        "top3": [{"day": d, "stress": round(daily[d], 6)} for d in top],
        "stressDrawdown": full["drawdown"],
        "stressDdPct": full["ddPct"],
        "exBest3": trimmed["net"],
        "trimDrawdown": trimmed["drawdown"],
        "trimDdPct": trimmed["ddPct"],
    }


def metrics(rows):
    result = swing.metrics(rows)
    result.update(stress_metrics(rows))
    gaps = sorted(r["gapGross"] for r in rows if r["overnight"])
    tail = gaps[: ceil(len(gaps) * 0.05)]
    result.update(
        gaps=len(gaps),
        gapWorst=min(gaps, default=0.0),
        gapTail=round(sum(tail) / len(tail), 6) if tail else 0.0,
        **{
            k: round(sum(r[k] for r in rows), 6)
            for k in (
                "gapGross",
                "afterGross",
                "beforeGross",
                "earlyGross",
                "simplePct",
            )
        },
    )
    return result


def pair(rows):
    return {"fixed": metrics(rows), "dynamic": metrics([sized(r) for r in rows])}


def select(options, days):
    scores = {}
    for key in RULES:
        rows = swing.window(options[key], days)
        if len(rows) < 90:
            continue
        stats = metrics(rows)
        daily = dict.fromkeys(days, 0.0)
        for row in rows:
            daily[row["exitTime"][:10]] += row["stress"]
        scores[key] = round(
            (
                stats["exBest3"]
                - stats["trimDrawdown"]
                + min(0.0, stats["gapTail"])
                - stdev(daily.values()) * sqrt(len(days))
            )
            / len(days),
            8,
        )
    if not scores:
        raise ValueError("隔夜规则训练不足 90 笔")
    return max(scores, key=scores.get), scores


def better(pair):
    a, b = pair["dynamic"], pair["fixed"]
    return (
        swing.better(pair)
        and a["exBest3"] > b["exBest3"]
        and a["trimDdPct"] <= b["trimDdPct"]
        and a["trimDrawdown"] <= b["trimDrawdown"]
        and a["stressDrawdown"] <= b["stressDrawdown"]
        and a["stressDdPct"] <= b["stressDdPct"]
    )


def walk(history, fees, *, trace=None):
    days = [r["day"] for r in history]
    if len(days) < TRAIN + FOLDS * 60:
        raise ValueError("五年训练与滚动验证样本不足")
    fees = swing_cost.validate_fees(fees)
    paths = tapes(history, fees, {s: RULES for s in SIDES})
    bounds = [TRAIN + (len(days) - TRAIN) * i // FOLDS for i in range(FOLDS + 1)]
    frozen = {
        "version": VERSION,
        "symbol": "IH0",
        "fees": fees,
        "capital": CAPITAL,
        "multiplier": MULTIPLIER,
        "limitPct": 100 * LIMIT,
        "start": days[0],
        "end": days[-1],
        "trainDays": TRAIN,
        "developmentDays": len(days),
        "sourceVersion": ih_source.VERSION,
    }
    for side, options in paths.items():
        folds = []
        walk_forward = []
        combined = {k: [] for k in ("roll", *BENCH)}
        for i, (a, b) in enumerate(pairwise(bounds), 1):
            train = days[a - TRAIN : a]
            test = days[a:b]
            key, _ = select(options, train)
            fitted = pair(swing.window(options[key], train))
            allocation = "dynamic" if better(fitted) else "fixed"
            for group, all_rows in combined.items():
                rows = swing.window(options[key if group == "roll" else group], test)
                all_rows.extend(rows)
                if trace is not None:
                    trace.append((side, group, i, rows))
                if group == "roll":
                    walk_forward.extend(
                        rows if allocation == "fixed" else [sized(r) for r in rows]
                    )
                    folds.append(
                        {
                            "sizing": allocation,
                            "trainStart": train[0],
                            "trainEnd": train[-1],
                            "start": test[0],
                            "end": test[-1],
                            "rule": key,
                            "label": describe(key),
                            "stats": pair(rows),
                        }
                    )
        last = days[-TRAIN:]
        key, scores = select(options, last)
        training = pair(swing.window(options[key], last))
        sizing = "dynamic" if better(training) else "fixed"
        stats = [f["stats"][f["sizing"]] for f in folds]
        frozen[side] = dict(
            rule=key,
            label=describe(key),
            sizing=sizing,
            train=training,
            scores=scores,
            folds=folds,
            walkForward=metrics(walk_forward),
            positive=sum(m["net"] > 0 for m in stats),
            stressPositive=sum(m["samples"] >= 10 and m["stress"] > 0 for m in stats),
            **{group: pair(rows) for group, rows in combined.items()},
        )
    return frozen


def _control_paths(frozen, prefix, history, trace, index):
    previous = prefix[-90:]
    paths = tapes(
        history,
        frozen["fees"],
        {s: [frozen[s]["rule"]] for s in SIDES},
        prefix=previous,
    )
    for side, options in paths.items():
        if trace is not None:
            for key, rows in options.items():
                trace.append((side, key if key in BENCH else "roll", index, rows))
    return paths


def independent(frozen, development, history, *, trace=None):
    days = [d["day"] for d in history]
    if (
        len(days) != INDEPENDENT
        or frozen["end"] != development[-1]["day"]
        or days[0] != swing.next_day(frozen["end"])
    ):
        raise ValueError("扩大独立区间须为冻结后紧邻的 240 个交易日")
    paths = _control_paths(frozen, development, history, trace, 9)
    result = dict(frozen, independentDates=[days[0], days[-1]])
    for side, choices in paths.items():
        model = frozen[side]
        rows = choices[model["rule"]]
        parts = []
        for i in range(0, INDEPENDENT, 60):
            group = days[i : i + 60]
            # Split this continuous OOS book by exit day, never reselect or
            # suppress a position just because it passes a reporting boundary.
            closed = [r for r in rows if group[0] <= r["exitTime"][:10] <= group[-1]]
            parts.append({"start": group[0], "end": group[-1], "stats": pair(closed)})
        result[side] = dict(
            model,
            independent=pair(rows),
            independentFolds=parts,
            **{k + "Independent": pair(choices[k]) for k in BENCH},
        )
    return result


def failures(model, test):
    reasons = []
    size = model["sizing"]
    for label, key, n in (
        ("最终训练", "train", 90),
        ("逐轮预定仓位", "walkForward", 120),
        ("滚动对照", "roll", 120),
        ("独立期", "independent", 60),
    ):
        m = model[key] if key == "walkForward" else model[key][size]
        if m["samples"] < n:
            reasons.append(f"{label}不足 {n} 笔")
        if m["stress"] <= 0 or m["exBest3"] <= 0:
            reasons.append(label + "压力净收益或剔除最佳三天后非正")
        if (
            max(m["ddPct"], m["stressDdPct"], m["trimDdPct"]) >= 100 * LIMIT
            or m["exBest3"] < m["trimDrawdown"]
            or m["stress"] < max(m["drawdown"], m["stressDrawdown"])
        ):
            reasons.append(label + "回撤超限或压力净额未覆盖回撤")
        if key != "walkForward" and size == "dynamic" and not better(model[key]):
            reasons.append(label + "动态仓位未持续优于固定一手")
    if (
        len(model["folds"]) != FOLDS
        or model["stressPositive"] < 6
        or any(f["stats"][f["sizing"]]["samples"] < 10 for f in model["folds"])
    ):
        reasons.append("滚动未达到每轮 10 笔且 6 轮压力盈利")
    parts = model["independentFolds"]
    if len(parts) != 4 or sum(p["stats"][size]["stress"] > 0 for p in parts) < 3:
        reasons.append("独立期压力盈利不足三段")
    final = test[size]
    if final["gaps"] != 1 or final["samples"] != 1:
        reasons.append("末两日没有完整跨日样本")
    elif (
        final["stress"] <= 0
        or max(final["ddPct"], final["stressDdPct"]) >= 100 * LIMIT
        or final["stress"] < max(final["drawdown"], final["stressDrawdown"])
    ):
        reasons.append("末两日压力净额未盈利或未覆盖回撤")
    return reasons


def validate(checked, prefix, history, *, trace=None):
    days = [d["day"] for d in history]
    if (
        len(days) != 2
        or prefix[-1]["day"] != checked["independentDates"][-1]
        or [prefix[-1]["day"], *days] != twoday.sessions("CFFEX", days[-1], 3)
    ):
        raise ValueError("末两日必须在独立样本之后")
    paths = _control_paths(checked, prefix, history, trace, 10)
    out = dict(
        checked,
        through=days[-1],
        testDates=days,
        gap95=quantile(prior_gaps([*prefix[-90:], *history])),
    )
    for side, choices in paths.items():
        model = checked[side]
        rows = choices[model["rule"]]
        test = pair(rows)
        reasons = failures(model, test)
        out[side] = dict(
            model,
            test=test,
            trades=rows if model["sizing"] == "fixed" else [sized(r) for r in rows],
            passed=not reasons,
            reasons=reasons,
            **{k + "Test": pair(choices[k]) for k in BENCH},
        )
    return out
