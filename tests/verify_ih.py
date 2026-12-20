"""Read-only IH overnight audit from a single offline snapshot.

The roll group alone is causal. original15/original30 use the very close
that defines the signal. Never pool benchmark rows with the roll group.
"""

import argparse
import csv
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from itertools import pairwise
from math import ceil, isclose, sqrt
from pathlib import Path
from unittest.mock import patch

from quant import ih_night as ih
from quant import ih_source, learning_data, risk, store, swing
from quant.regime_service import ZONE
from quant.sentinel_learning import _digest
from tests.verify_risk import check, compact, read
from tests.verify_swing import HEADER as BASE_HEADER
from tests.verify_swing import MONEY, enrich, exit_path, prices, series

SYMBOL = "IH0"
GROUPS = ("roll", "original15", "original30")
SIZES = {"固定": "fixed", "动态": "dynamic"}
LEGS = {
    "beforeGross": "入场至收盘元",
    "gapGross": "隔夜跳空元",
    "afterGross": "次开至退出元",
    "earlyGross": "平今早退毛利元",
}
MARKS = {
    "worst": "最差浮动净元",
    "best": "最佳浮动净元",
    "retrace": "持仓内回撤元",
    "retracePeak": "回撤起点净元",
}
HEADER = [
    *BASE_HEADER,
    "信号回看分钟",
    "信号涨跌点",
    "ATR14",
    "历史绝对跳空率P95",
    "跨日入场日收盘",
    "次交易日开盘",
    "单笔有向毛收益百分比",
    "独立子段",
    *(
        prefix + label
        for prefix in SIZES
        for label in [
            *LEGS.values(),
            "回撤起点净元",
            *("压力" + v for v in MARKS.values()),
            "区间压力前三日",
        ]
    ),
]


def near(a, b, label, tol=1e-6):
    check(isclose(a, b, abs_tol=tol, rel_tol=0), f"{label}: {a} != {b}")


def load(db, dates, now, prior=()):
    matches = db.execute(
        "SELECT value FROM records WHERE area='learning_minutes/IH0' AND key BETWEEN ? AND ? ORDER BY key",
        (dates[0], dates[-1]),
    )
    records = [json.loads(v) for (v,) in matches]
    check([r["day"] for r in records] == dates, "incomplete historical dates")
    return enrich(db, SYMBOL, records, now, prior[-2:])


def load_pair(db, trial, report, now, prior):
    raw = read(db, "learning_input", SYMBOL)
    check(raw["id"] == report["id"] == trial["report_id"], "final pair ID")
    check(
        raw["digest"] == trial["pairHash"] == _digest(raw["bars"]), "held-out pair hash"
    )
    learning_data.verify_pair(report, raw["bars"], now)
    records = [
        {
            "day": d["day"],
            "contract": d["contract"],
            "bars": raw["bars"][i * 240 : (i + 1) * 240],
        }
        for i, d in enumerate(report["validation"])
    ]
    result = enrich(db, SYMBOL, records, now, prior[-2:])
    check(_digest(result) == trial["holdoutHash"], "held-out contract months")
    return result


def walk(history, fees, trace):
    """Check each call to the production window selector, including training."""
    original = swing.window
    windows = set()

    def isolated(rows, days):
        start, end = days[0], days[-1]
        selected = original(rows, days)
        expected = [r for r in rows if start <= r["time"][:10] < r["due"][:10] <= end]
        check(selected == expected, "signal or scheduled exit outside its window")
        windows.add((start, end))
        return selected

    with patch.object(swing, "window", isolated):
        fresh = ih.walk(history, fees, trace=trace)
    days = [r["day"] for r in history]
    bounds = [360 + (len(days) - 360) * i // 8 for i in range(9)]
    expected = {(days[-360], days[-1])}
    for i, (start, end) in enumerate(pairwise(bounds)):
        train = days[start - 360], days[start - 1]
        test = days[start], days[end - 1]
        expected.update([train, test])
        for side in ih.SIDES:
            fold = fresh[side]["folds"][i]
            check(
                train == (fold["trainStart"], fold["trainEnd"])
                and test == (fold["start"], fold["end"]),
                "wrong train/test spans",
            )
    check(windows == expected, "missing or extra selection windows")
    return fresh


def gap_series(history):
    """Lag each entry by a whole trading date. Use previous month's own prices."""
    past = []
    for old, new in pairwise(history):
        if old["expiry"] >= new["day"]:
            gap = abs(
                series(new, old["contract"])[0]["open"] / old["bars"][-1]["close"] - 1
            )
            past.append(gap)
    past = sorted(past[-60:])
    return past[ceil(0.95 * len(past)) - 1] if past else 0.0


def events(history, dates, side, key):
    """Reconstruct every eligible signal from closes and ATR, without model signals."""
    original = key in GROUPS[1:]
    if original:
        offset, end, length, strength = 240, 30, int(key[-2:]), 0
    else:
        start, end, length, strength = map(int, key.split("-"))
        check(
            start in (95, 105, 114)
            and end in (5, 30, 55)
            and length in (15, 30)
            and strength in (0, 35),
            "unknown rule",
        )
        offset = 120 + start
    sign = 1 if side == "long" else -1
    calendar = [r["day"] for r in history]
    index = calendar.index(dates[0])
    check(
        index > 0 and calendar[index : index + len(dates)] == dates,
        "non-contiguous block",
    )
    for i in range(index, index + len(dates) - 1):
        prior, today, following = history[i - 1 : i + 2]
        if following["day"] > prior["expiry"]:
            continue
        code = prior["contract"]
        bars, nxt = series(today, code), series(following, code)
        visible = bars[:offset]
        if not visible[-1]["volume"] or (not original and not bars[offset]["volume"]):
            continue
        atr = max(
            0.2,
            sum(
                max(a["close"], b["high"]) - min(a["close"], b["low"])
                for a, b in pairwise(visible[-15:])
            )
            / 14,
        )
        delta = round(visible[-1]["close"] - visible[-1 - length]["close"], 8)
        if -sign * delta <= strength / 100 * atr * sqrt(length):
            continue
        stamp = visible[-1]["time"]
        entry = visible[-1]["close"] if original else bars[offset]["open"]
        due = nxt[end - 1]["time"]
        distance = atr * 8
        initial = round((entry - sign * distance) * 5) / 5
        target = round((entry + sign * 1.8 * distance) * 5) / 5
        blocks = [bars[offset:], nxt[:end]]
        if original:
            bar = nxt[29]
            check(bar["volume"] and due.endswith(" 10:00:00"), "benchmark exit")
            target = stop = None
            fill, reason = bar["close"], "原版十点退出"
        else:
            bar, fill, stop, reason = exit_path(
                blocks, entry, sign, initial, target, distance, due
            )
        held = bar["time"][:10] != today["day"]
        yield {
            "identity": {
                "time": stamp,
                "priorDay": prior["day"],
                "rule": key,
                "side": side,
                "sign": sign,
                "contract": code,
                "entry": entry,
                "initialStop": None if original else initial,
                "stop": stop,
                "target": target,
                "due": due,
                "exit": fill,
                "exitTime": bar["time"],
                "exitReason": reason,
                "overnight": held,
                "lots": 1,
                "multiplier": 300,
                "overnightClose": bars[-1]["close"] if held else None,
                "nextOpen": nxt[0]["open"] if held else None,
            },
            "initial": initial,
            "blocks": blocks,
            "exitOpen": bar["open"],
            "expiry": prior["expiry"],
            "main": today["contract"],
            "exitMain": (following if held else today)["contract"],
            "gap95": gap_series(history[:i]),
            "length": length,
            "delta": delta,
            "atr": atr,
        }


def trajectory(event):
    """Produce a separate conservative intrabar liquidation path."""
    r = event["identity"]
    for block in event["blocks"]:
        for b in block:
            if not b["volume"]:
                continue
            old = b["time"][:10] != r["time"][:10]
            hi, lo = (b["high"], b["low"]) if r["sign"] == 1 else (b["low"], b["high"])
            last = b["time"] == r["exitTime"]
            if r["rule"] in GROUPS[1:]:
                yield hi, old
                yield lo, old
            else:
                opened = b["open"]
                if last and (
                    r["exitReason"] == "跳空止损"
                    or r["sign"] * (opened - r["target"]) >= 0
                ):
                    yield r["exit"], old
                    return
                yield opened, old
                if last and r["exitReason"] in ("止损", "跟踪止盈"):
                    yield (
                        (hi if r["sign"] * (hi - r["target"]) < 0 else r["target"]),
                        old,
                    )
                else:
                    if not (last and r["exitReason"] == "目标止盈"):
                        yield hi, old
                    yield lo, old
            if last:
                yield r["exit"], old
                return
    raise AssertionError("missing exit price")


def check_marks(row, event, fees):
    """Independently compute floating equity at each path point, costs included."""
    marks = [
        prices(row["entry"], p, row["sign"], fees, 300, old)
        for p, old in trajectory(event)
    ]
    for key, summary in (("net", row), ("stress", row["stressMarks"])):
        values = [0.0, *(m[key] for m in marks)]
        worst = max_drop = high = 0.0
        for amount in values:
            high = max(high, amount)
            worst = min(worst, amount)
            max_drop = max(max_drop, high - amount)
        near(summary["worst"], worst, "minimum liquidation")
        near(summary["best"], high, "maximum liquidation")
        near(summary["retrace"], max_drop, "intratrade drawdown")
        # Two different peaks may give the same maximum loss.
        peak = summary["retracePeak"]
        high = 0.0
        for amount in values:
            high = max(high, amount)
            if abs(high - peak) < 1e-6 and abs(high - amount - max_drop) < 1e-6:
                break
        else:
            raise AssertionError("invalid drawdown peak")


def cash(row, event, fees):
    actual = event["identity"]
    for field, value in actual.items():
        check(row[field] == value, f"{row['time']} {field} changed")
    sign, entry, fill = row["sign"], row["entry"], row["exit"]
    near(row["gap95"], event["gap95"], "previous 60 gaps", 1e-12)
    near(row["distance"], 8 * event["atr"], "distance")
    extreme = entry * (1 - sign * event["gap95"])
    risk_per_lot = max(
        -round(prices(entry, p, sign, fees, 300, held)["stress"], 8)
        for p, held in (
            (event["initial"], False),
            (event["initial"], True),
            (extreme, True),
        )
    )
    near(row["riskPerLot"], risk_per_lot, "risk per lot")
    capacity = min(
        2,
        int(ih.CAPITAL / ((entry + fees["tick"] * (1 + fees["slip"])) * 300)),
        int(ih.CAPITAL * risk.RISK / risk_per_lot),
    )
    check(
        row["dynamicLots"] == max(1, capacity) and row["overBudget"] == (capacity < 1),
        "capital or gap sizing",
    )
    check_marks(row, event, fees)
    dynamic = ih.sized(row)
    for field in actual.keys() - {"lots"}:
        check(row[field] == dynamic[field], f"scaled trajectory {field}")
    check(dynamic["lots"] == row["dynamicLots"], "dynamic count")
    close, opening = row["overnightClose"], row["nextOpen"]
    segments = (
        (close - entry, opening - close, fill - opening, 0.0)
        if row["overnight"]
        else (0.0, 0.0, 0.0, fill - entry)
    )
    expected = prices(entry, fill, sign, fees, 300, row["overnight"])
    for k, pts in zip(LEGS, segments, strict=True):
        expected[k] = sign * pts * 300
    for trade in (row, dynamic):
        lots = trade["lots"]
        for field, value in expected.items():
            near(trade[field], value * lots, field)
        near(trade["simplePct"], 100 * sign * (fill / entry - 1), "gross percent")
        for key in MARKS:
            near(trade[key], row[key] * lots, key)
            near(trade["stressMarks"][key], row["stressMarks"][key] * lots, key)
    return dynamic


def drawdown(rows, *, stress=False, drop=()):
    """Fold whole-date deletions into a fresh account curve, preserving intratrade extrema."""
    equity = peak = amount = pct = 0.0
    for row in rows:
        if row["exitTime"][:10] in drop:
            continue
        marks = row["stressMarks"] if stress else row
        amount = max(amount, peak - (equity + marks["worst"]), marks["retrace"])
        pct = max(
            pct,
            100 * (peak - (equity + marks["worst"])) / (ih.CAPITAL + peak),
            100 * marks["retrace"] / (ih.CAPITAL + equity + marks["retracePeak"]),
        )
        peak = max(peak, equity + marks["best"])
        equity += row["stress"] if stress else row["net"]
    return equity, amount, pct


def metrics(rows, stats):
    """Verify daily P&L, stress rankings, all three drawdowns and the gap tail."""
    check(ih.pair(rows) == stats, "trace totals differ")
    for size, book in (("fixed", rows), ("dynamic", [ih.sized(r) for r in rows])):
        summary = stats[size]
        daily = defaultdict(float)
        for r in book:
            daily[r["exitTime"][:10]] += r["stress"]
        top = sorted(daily, key=lambda d: (-daily[d], d))[:3]
        check(
            summary["top3"] == [{"day": d, "stress": round(daily[d], 6)} for d in top],
            "top stress exit dates",
        )
        check(
            summary["activeDays"] == len(daily) and summary["samples"] == len(book),
            "active days",
        )
        for stress, remove, fields in (
            (False, (), ("net", "drawdown", "ddPct")),
            (True, (), ("stress", "stressDrawdown", "stressDdPct")),
            (True, top, ("exBest3", "trimDrawdown", "trimDdPct")),
        ):
            values = drawdown(book, stress=stress, drop=remove)
            for field, value in zip(fields, values, strict=True):
                near(summary[field], value, field, 1e-5)
        near(
            sum(v for d, v in daily.items() if d not in top),
            summary["exBest3"],
            "whole-day deletion",
        )
        gaps = sorted(r["gapGross"] for r in book if r["overnight"])
        tail = gaps[: ceil(len(gaps) / 20)]
        check(len(gaps) == summary["gaps"] == summary["overnights"], "gap count")
        near(summary["gapWorst"], min(gaps, default=0.0), "worst gap")
        near(summary["gapTail"], sum(tail) / len(tail) if tail else 0.0, "5% gap tail")
        for key in ("gross", "fees", "slippage", "net", "stress", "simplePct", *LEGS):
            near(summary[key], sum(r[key] for r in book), key, 1e-5)
        near(summary["gross"], sum(summary[k] for k in LEGS), "gross decomposition")


def export(row, dyn, event, group, fold, dates, stats):
    label = "滚动" if fold <= 8 else ("独立" if fold == 9 else "末两日")
    day = row["exitTime"][:10]
    sub = 1 + dates.index(day) // 60 if fold == 9 else None
    fields = [
        SYMBOL,
        "多" if row["side"] == "long" else "空",
        label,
        group,
        fold,
        row["rule"],
        row["priorDay"],
        row["contract"],
        event["expiry"],
        row["time"],
        event["main"],
        row["exitTime"],
        event["exitMain"],
        row["due"],
        row["exitReason"],
        "平昨" if row["overnight"] else "平今",
        row["entry"],
        row["exit"],
        event["exitOpen"],
        row["initialStop"],
        row["stop"],
        row["target"],
        row["multiplier"],
        row["riskPerLot"],
        int(row["overBudget"]),
        1,
        dyn["lots"],
        *(trade[key] for trade in (row, dyn) for key in MONEY),
        event["length"],
        event["delta"],
        event["atr"],
        event["gap95"],
        row["overnightClose"],
        row["nextOpen"],
        row["simplePct"],
        sub,
    ]
    for size, trade in zip(SIZES.values(), (row, dyn), strict=True):
        fields.extend(
            [
                *(trade[k] for k in LEGS),
                trade["retracePeak"],
                *(trade["stressMarks"][k] for k in MARKS),
                int(any(item["day"] == day for item in stats[size]["top3"])),
            ]
        )
    check(len(fields) == len(HEADER), "export columns")
    return fields


def audit(trial, history, trace):
    paths = {(s, g, n): r for s, g, n, r in trace}
    check(len(paths) == len(trace) == 60, "each group needs 10 traces for each side")
    calendar = [r["day"] for r in history]
    output = []
    for side in ih.SIDES:
        policy = trial[side]
        for group in GROUPS:
            cross = []
            last_exit = ""
            for n in range(1, 11):
                rows = paths[side, group, n]
                rule = policy["rule"] if group == "roll" else group
                if n <= 8:
                    fold = policy["folds"][n - 1]
                    dates = [d for d in calendar if fold["start"] <= d <= fold["end"]]
                    if group == "roll":
                        rule = fold["rule"]
                        metrics(rows, fold["stats"])
                    stats = policy[group]
                    cross.extend(rows)
                elif n == 9:
                    dates = calendar[-242:-2]
                    stats = policy[
                        "independent" if group == "roll" else group + "Independent"
                    ]
                    metrics(rows, stats)
                    if group == "roll":
                        cuts = [(dates[i], dates[i + 59]) for i in range(0, 240, 60)]
                        for (start, end), part in zip(
                            cuts, policy["independentFolds"], strict=True
                        ):
                            check(
                                (start, end) == (part["start"], part["end"]),
                                "independent partition",
                            )
                            closed = [
                                r for r in rows if start <= r["exitTime"][:10] <= end
                            ]
                            metrics(closed, part["stats"])
                else:
                    dates = calendar[-2:]
                    stats = policy["test" if group == "roll" else group + "Test"]
                    metrics(rows, stats)
                    if group == "roll":
                        chosen = (
                            rows
                            if policy["sizing"] == "fixed"
                            else [ih.sized(r) for r in rows]
                        )
                        check(chosen == policy["trades"], "selected final sizing")
                expected = events(history, dates, side, rule)
                for row, event in zip(rows, expected, strict=True):
                    check(
                        last_exit <= row["time"] < row["exitTime"] <= row["due"]
                        and row["due"][:10] <= dates[-1],
                        "overlap or leakage",
                    )
                    last_exit = row["exitTime"]
                    dynamic = cash(row, event, trial["fees"])
                    output.append(export(row, dynamic, event, group, n, dates, stats))
            metrics(cross, policy[group])
    return output


def reconstruct(db):
    now = datetime.now(ZONE)
    state = read(db, "ih_state", SYMBOL)
    reference = read(db, "sentinel_review", SYMBOL)
    check(not state.get("error") and not reference.get("error"), "stale state")
    trial = read(db, "ih_trials/IH0", state["id"])
    fees = trial["fees"]
    report = reference["latest"]
    check(report["symbol"] == trial["symbol"] == SYMBOL, "wrong symbol")
    expected_id = _digest([ih.VERSION, ih_source.VERSION, report["id"], fees])
    check(state["target"] == trial["id"] == state["id"] == expected_id, "trial ID")
    days = ih.dates(report["through"])
    development_dates, independent_dates, pair_dates = (
        days[:-242],
        days[-242:-2],
        days[-2:],
    )
    check(
        len(development_dates) >= ih.TRAIN + 60 * ih.FOLDS
        and len(independent_dates) == 240
        and pair_dates == report["dates"],
        "five-year boundaries",
    )

    # Prove the selected policy against the development snapshot first.
    dev = load(db, development_dates, now)
    train_id = _digest([SYMBOL, ih.VERSION, ih_source.VERSION, fees, dev])
    frozen = read(db, "ih_frozen", train_id)
    check(train_id == trial["trainId"] == frozen["trainId"], "training hash")
    trace = []
    fresh = walk(dev, fees, trace)
    check(
        all(frozen[k] == v for k, v in fresh.items()),
        "selection or development metrics",
    )
    check(len(trace) == 48, "roll traces")
    # Verify the final training ledger independently of the evaluation tapes.
    last = development_dates[-360:]
    chosen = ih.tapes(
        dev,
        fees,
        {
            s: sorted({frozen[s]["rule"]} | {f["rule"] for f in frozen[s]["folds"]})
            for s in ih.SIDES
        },
    )
    for side in ih.SIDES:
        policy = frozen[side]
        walk_forward = []
        for fold in policy["folds"]:
            original = chosen[side][fold["rule"]]
            fit = [
                r
                for r in original
                if fold["trainStart"] <= r["time"][:10]
                and r["due"][:10] <= fold["trainEnd"]
            ]
            allocation = "dynamic" if ih.better(ih.pair(fit)) else "fixed"
            check(
                allocation == fold["sizing"],
                "fold allocation used information after training",
            )
            for r in original:
                if fold["start"] <= r["time"][:10] and r["due"][:10] <= fold["end"]:
                    walk_forward.append(ih.sized(r) if allocation == "dynamic" else r)
        check(ih.metrics(walk_forward) == policy["walkForward"], "causal rolling book")
        rows = swing.window(chosen[side][policy["rule"]], last)
        metrics(rows, policy["train"])
        for row, event in zip(
            rows, events(dev, last, side, policy["rule"]), strict=True
        ):
            cash(row, event, fees)

    segment = load(db, independent_dates, now, dev)
    independent_id = _digest([train_id, segment])
    checked = read(db, "ih_independent", independent_id)
    check(
        independent_id == trial["independentId"] == checked["independentId"],
        "independent hash",
    )
    with patch.object(
        ih, "select", side_effect=AssertionError("post-freeze selection")
    ):
        result = ih.independent(frozen, dev, segment, trace=trace)
        check(all(checked[k] == v for k, v in result.items()), "independent metrics")
        check(len(trace) == 54, "independent traces")
        final = load_pair(db, trial, report, now, segment)
        replay = ih.validate(checked, dev + segment, final, trace=trace)
    for key, value in replay.items():
        if key in ih.SIDES:
            check(
                all(trial[key][k] == v for k, v in value.items()),
                f"{key} holdout or gating",
            )
        else:
            check(trial[key] == value, f"final {key}")
    history = dev + segment + final
    check(
        trial["contracts"] == {h["day"]: h["contract"] for h in history},
        "daily contracts",
    )
    check(
        trial["extraMonths"] == sum(len(h["previous"]) for h in history),
        "old monthly archive",
    )
    near(trial["gap95"], gap_series(history), "last known gap P95", 1e-12)
    check(
        datetime.fromisoformat(trial["locked"])
        <= datetime.fromisoformat(trial["checked"])
        <= datetime.fromisoformat(trial["created"]),
        "commit order",
    )
    out = audit(trial, history, trace)
    summary = compact(trial)
    summary["source"] = {
        "name": ih_source.NAME,
        "url": ih_source.URL,
        "expected": ih_source.VERSION,
    }
    return out, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()
    paths = [p.resolve() for p in (args.csv, args.summary) if p]
    if len(paths) != len(set(paths)) or any(p.exists() for p in paths):
        parser.error("export paths must be distinct and new")
    with closing(
        sqlite3.connect(store.DB.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        rows, summary = reconstruct(db)
    check(len(rows) == len({(r[1], r[3], r[9]) for r in rows}), "duplicate signals")
    for side in ih.SIDES:
        model = summary[side]
        size = model["sizing"]
        print(side, model["rule"], size, "passed", model["passed"])
        for phase in ("roll", "independent", "test"):
            s = model[phase][size]
            print(
                phase, s["samples"], s["net"], s["stress"], s["exBest3"], s["trimDdPct"]
            )
    print(
        len(rows), "rows,", sum(r[7] != r[12] for r in rows), "exits using prior month"
    )
    if args.csv:
        with args.csv.open("x", encoding="utf-8-sig", newline="") as output:
            writer = csv.writer(output)
            writer.writerow(HEADER)
            writer.writerows(sorted(rows, key=lambda r: (r[9], r[1], r[3])))
    if args.summary:
        with args.summary.open("x", encoding="utf-8") as output:
            json.dump(
                {SYMBOL: summary}, output, ensure_ascii=False, allow_nan=False, indent=2
            )
            output.write("\n")


if __name__ == "__main__":
    main()
