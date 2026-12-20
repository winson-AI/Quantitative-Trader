"""Rebuild swing trials offline from one read-only SQLite snapshot.

The roll rows are a choice between day and night benchmarks. Do not pool
those three groups, or combine the independent holdout with rolling trades.
"""

import argparse
import csv
import json
import sqlite3
from datetime import datetime
from itertools import pairwise
from math import isclose, sqrt
from pathlib import Path
from unittest.mock import patch

from quant import (
    intraday,
    learning_data,
    regime,
    risk,
    store,
    swing,
    swing_cost,
    swing_data,
)
from quant import regime_service as svc
from tests.verify_risk import check, compact, read

GROUPS = ("roll", "day", "night")
PLANS = {"day": (60, 235, False), "longnight": (60, 55, True), "late": (210, 55, True)}
MONEY = {
    "openFee": "开仓手续费元",
    "closeFee": "平仓手续费元",
    "gross": "毛利元",
    "fees": "手续费元",
    "slippage": "滑点元",
    "net": "净利元",
    "stressFees": "压力手续费元",
    "stressSlippage": "压力滑点元",
    "stress": "压力净利元",
    "feeZeroSlip": "零滑点手续费元",
    "slipStep": "每边多一跳成本元",
    "worst": "最差浮动净元",
    "best": "最佳浮动净元",
    "retrace": "持仓内回撤元",
}
HEADER = [
    "品种",
    "方向",
    "区间",
    "组别",
    "窗口",
    "参数",
    "前一交易日",
    "前日已知月份",
    "该月到期日",
    "信号时间",
    "信号日收盘主连",
    "退出时间",
    "退出日收盘主连",
    "计划退出",
    "退出原因",
    "平仓类别",
    "模拟入场",
    "模拟退出",
    "退出分钟开盘价",
    "初始止损",
    "退出时止损",
    "止盈",
    "每点元",
    "每手风险元",
    "超预算",
    "固定手数",
    "动态手数",
    *(prefix + label for prefix in ("固定", "动态") for label in MONEY.values()),
]


def enrich(db, symbol, records, now, prior=()):
    """Rebuild swing_data.load without downloads, writes or cache refresh."""
    output = []
    recent = [r["contract"] for r in prior[-2:]]
    for record in records:
        day, code, bars = record["day"], record["contract"], record["bars"]
        expiry = swing_data.expiry(code)
        check(code[:2] == symbol[:2] and day <= expiry, f"{day} expired main month")
        check(
            len(bars) == 240 and all(b["time"][:10] == day for b in bars),
            f"{day} minute labels",
        )
        check(
            [len(s) for s in intraday._segments(bars)] == [120, 120],
            f"{day} minute gap",
        )
        extra = {}
        for old in set(recent) - {code}:
            if swing_data.expiry(old) < day:
                continue
            cache = read(db, "swing_minutes/" + old, day)
            ref = read(db, "learning_exchange", day)[old]
            check(
                cache["minuteSource"] == "天勤" and cache["daily"] == ref,
                f"{day} {old} source",
            )
            check(
                ref["date"] == day
                and ref["contract"] == old
                and ref["provider"] == "中金所",
                f"{day} wrong former-month daily record",
            )
            extra[old] = learning_data._verify(cache["bars"], day, now, ref)
        output.append(
            {
                "day": day,
                "contract": code,
                "expiry": expiry,
                "bars": bars,
                "previous": extra,
            }
        )
        recent = [*recent[-1:], code]
    return output


def series(day, code):
    return day["bars"] if day["contract"] == code else day["previous"][code]


def prices(entry, exit_price, sign, fees, mult, old):
    """Price one lot directly in yuan, charging the rate at actual exit."""
    close = fees["overnight"] if old else fees["close"]
    slip = fees["tick"] * fees["slip"]
    extra = slip + fees["tick"]

    def legs(offset):
        return (
            (entry + sign * offset) * fees["open"] * mult / 10000,
            (exit_price - sign * offset) * close * mult / 10000,
        )

    opening, closing = legs(slip)
    gross = sign * (exit_price - entry) * mult
    net = gross - opening - closing - 2 * slip * mult
    stress = gross - sum(legs(extra)) - 2 * extra * mult
    return {
        "openFee": opening,
        "closeFee": closing,
        "gross": gross,
        "fees": opening + closing,
        "slippage": 2 * slip * mult,
        "net": net,
        "stressFees": sum(legs(extra)),
        "stressSlippage": 2 * extra * mult,
        "stress": stress,
        "slipStep": net - stress,
        "feeZeroSlip": sum(legs(0)),
    }


def exit_path(blocks, entry, sign, stop, target, distance, due):
    """Only completed closes can move a stop. Opening gaps precede touches."""
    for seq in blocks:
        for bar in seq:
            if not bar["volume"]:
                continue
            opening = bar["open"]
            adverse = bar["low"] if sign == 1 else bar["high"]
            favorable = bar["high"] if sign == 1 else bar["low"]
            if sign * (opening - stop) <= 0:
                return bar, opening, stop, "跳空止损"
            if sign * (opening - target) >= 0:
                return bar, target, stop, "目标止盈"
            if sign * (adverse - stop) <= 0:
                return (
                    bar,
                    stop,
                    stop,
                    "跟踪止盈" if (stop - entry) * sign > 0 else "止损",
                )
            if sign * (favorable - target) >= 0:
                return bar, target, stop, "目标止盈"
            if bar["time"] == due:
                return bar, bar["close"], stop, "到期平仓"
            if sign * (bar["close"] - entry) >= distance:
                line = round((bar["close"] - sign * distance) * 5) / 5
                stop = max(stop, line) if sign == 1 else min(stop, line)
    raise AssertionError("position not closed by scheduled deadline")


def candidates(series_by_date, dates, side, key):
    """Recreate all eligible entries, purging by scheduled date before exits."""
    plan, mode, strength, width = swing.RULES[key]
    idx, end, night = PLANS[plan]
    sign = 1 if side == "long" else -1
    for i, day in enumerate(dates):
        if night and i + 1 == len(dates):
            continue
        prior, today = series_by_date[day]
        code = prior["contract"]
        deadline = dates[i + int(night)]
        if deadline > prior["expiry"]:
            continue
        bars = series(today, code)
        prefix = bars[idx - 60 : idx]
        if not prefix[-1]["volume"] or not bars[idx]["volume"]:
            continue
        ranges = [
            max(a["close"], b["high"]) - min(a["close"], b["low"])
            for a, b in pairwise(prefix[-15:])
        ]
        atr = max(0.2, sum(ranges) / 14)
        delta = round(prefix[-1]["close"] - prefix[0]["open"], 8)
        if sign * (1 if mode == "trend" else -1) * delta / (atr * sqrt(60)) <= strength:
            continue
        due = deadline + (" 10:25:00" if night else " 14:55:00")
        blocks = (
            [bars[idx:], series(series_by_date[deadline][1], code)[:end]]
            if night
            else [bars[idx:end]]
        )
        yield prior, today, prefix[-1]["time"], blocks, due, width * atr


def audit_rows(trial, side, name, fold, days, by_date, key, rows):
    sym, fees, mult = trial["symbol"], trial["fees"], trial["multiplier"]
    sign = 1 if side == "long" else -1
    result = []
    previous = ""
    expected = candidates(by_date, days, side, key)
    for r, (prior, today, stamp, blocks, due, distance) in zip(
        rows, expected, strict=True
    ):
        entry = blocks[0][0]["open"]
        stop = round((entry - sign * distance) * 5) / 5
        target = round((entry + sign * 1.8 * distance) * 5) / 5
        bar, price, line, reason = exit_path(
            blocks, entry, sign, stop, target, distance, due
        )
        ts = bar["time"]
        check(
            previous <= stamp < ts <= due and due[:10] <= days[-1],
            f"{stamp} overlap or leakage",
        )
        previous = ts
        old = stamp[:10] != ts[:10]
        budget = max(
            -round(prices(entry, stop, sign, fees, mult, flag)["stress"], 8)
            for flag in (False, True)
        )
        cap = min(
            2,
            int(swing.CAPITAL / ((entry + fees["tick"] * (fees["slip"] + 1)) * mult)),
            int(swing.CAPITAL * risk.RISK / budget),
        )
        expected_fields = {
            "time": stamp,
            "rule": key,
            "contract": prior["contract"],
            "side": side,
            "sign": sign,
            "entry": entry,
            "initialStop": stop,
            "target": target,
            "stop": line,
            "due": due,
            "exit": price,
            "exitTime": ts,
            "exitReason": reason,
            "overnight": old,
            "lots": 1,
            "multiplier": mult,
            "dynamicLots": max(1, cap),
            "overBudget": cap < 1,
        }
        for field, value in expected_fields.items():
            check(r[field] == value, f"{sym} {stamp} {field}: {r[field]} != {value}")
        check(isclose(r["riskPerLot"], budget, abs_tol=1e-6), f"{stamp} stop budget")
        dynamic = swing.scale(r, r["dynamicLots"])
        for field in expected_fields.keys() - {"lots"}:
            check(dynamic[field] == r[field], f"{stamp} path changed by sizing")
        for field, value in prices(entry, price, sign, fees, mult, old).items():
            for trade in (r, dynamic):
                check(
                    isclose(
                        trade[field], value * trade["lots"], rel_tol=0, abs_tol=1e-6
                    ),
                    f"{sym} {stamp} {field} pricing",
                )
        result.append(
            [
                sym,
                "多" if sign == 1 else "空",
                "滚动" if fold else "留出",
                name,
                fold,
                key,
                prior["day"],
                prior["contract"],
                prior["expiry"],
                stamp,
                today["contract"],
                ts,
                by_date[ts[:10]][1]["contract"],
                due,
                reason,
                "平昨" if old else "平今",
                entry,
                price,
                bar["open"],
                stop,
                line,
                target,
                mult,
                r["riskPerLot"],
                int(cap < 1),
                1,
                dynamic["lots"],
                *(trade[field] for trade in (r, dynamic) for field in MONEY),
            ]
        )
    return result


def walk_checked(history, fees, symbol):
    """Independently enforce scheduled-exit isolation on every candidate slice."""
    original = swing.window
    intervals = set()

    def purged(tape, days):
        start, end = days[0], days[-1]
        intervals.add((start, end))
        selected = original(tape, days)
        expected = [r for r in tape if start <= r["time"][:10] <= r["due"][:10] <= end]
        check(
            selected == expected,
            f"{symbol} {start}–{end} scheduled exit crosses boundary",
        )
        return selected

    trace = []
    with patch.object(swing, "window", purged):
        fresh = swing.walk(history, fees, symbol, trace=trace)
    check(len(trace) == 2 * 3 * 8, "incomplete traces")
    check(
        (history[-swing.TRAIN]["day"], history[-1]["day"]) in intervals,
        "final training window",
    )
    return fresh, {(side, name, n): rows for side, name, n, rows in trace}, intervals


def reconstruct(db, symbol):
    now = datetime.now(svc.ZONE)
    state = read(db, "swing_state", symbol)
    reference = read(db, "sentinel_review", symbol)
    check(not state.get("error") and not reference["error"], symbol + " stale trial")
    report = reference["latest"]
    trial = read(db, svc._area(symbol, swing), state["id"])
    fees = svc._fees(swing)
    check(
        state["id"]
        == state["target"]
        == trial["id"]
        == svc._target(report, fees, swing),
        "trial ID",
    )
    dates = risk.dates(report["through"])
    days, pair_days = dates[:-2], dates[-2:]
    check(pair_days == report["dates"], "holdout dates")
    query = (
        "SELECT value FROM records WHERE area=? AND key BETWEEN ? AND ? ORDER BY key"
    )
    cache = [
        json.loads(v)
        for (v,) in db.execute(query, ("learning_minutes/" + symbol, days[0], days[-1]))
    ]
    check([d["day"] for d in cache] == days, symbol + " incomplete dates")
    history = enrich(db, symbol, cache, now)
    train_id = svc._digest([symbol, swing.VERSION, fees, history])
    check(train_id == trial["trainId"], symbol + " development hash")
    frozen = read(db, "swing_frozen", train_id)
    check(
        frozen["trainId"] == train_id and trial["locked"] == frozen["locked"],
        "freeze metadata",
    )
    fresh, trace, intervals = walk_checked(history, fees, symbol)
    check(all(frozen[k] == v for k, v in fresh.items()), "frozen choices or metrics")
    bounds = [swing.TRAIN + i * (len(days) - swing.TRAIN) // 8 for i in range(9)]
    by_date = {b["day"]: (a, b) for a, b in pairwise(history)}
    out = []
    for side in swing.SIDES:
        model = frozen[side]
        groups = {name: [] for name in GROUPS}
        for n, (a, b) in enumerate(pairwise(bounds), 1):
            fold = model["folds"][n - 1]
            tr = (days[a - swing.TRAIN], days[a - 1])
            test = (days[a], days[b - 1])
            check(
                tr == (fold["trainStart"], fold["trainEnd"]) and tr in intervals,
                "training boundary",
            )
            check(
                test == (fold["start"], fold["end"]) and test in intervals,
                "test boundary",
            )
            for name in GROUPS:
                rows = trace[side, name, n]
                key = fold["choices"][name]
                if name == "roll":
                    check(
                        rows == trace[side, swing.family(key), n],
                        "choice diverged from benchmark",
                    )
                else:
                    check(swing.family(key) == name, "incorrect benchmark")
                stats = fold["stats" if name == "roll" else name]
                check(swing.pair(rows) == stats, "fold sizing metrics")
                groups[name].extend(rows)
                out.extend(
                    audit_rows(trial, side, name, n, days[a:b], by_date, key, rows)
                )
        for name, rows in groups.items():
            check(swing.pair(rows) == model[name], name + " aggregate across folds")

    # No holdout records are loaded until the frozen walk and both paths agree.
    pair = read(db, "learning_input", symbol)
    check(pair["id"] == trial["report_id"] == report["id"], "report ID")
    check(
        pair["digest"] == svc._digest(pair["bars"]) == trial["pairHash"],
        "raw pair hash",
    )
    learning_data.verify_pair(report, pair["bars"], now)
    records = [
        {
            "day": d["day"],
            "contract": d["contract"],
            "bars": pair["bars"][i * 240 : (i + 1) * 240],
        }
        for i, d in enumerate(report["validation"])
    ]
    holdout = enrich(db, symbol, records, now, history[-2:])
    check(trial["holdoutHash"] == svc._digest(holdout), "holdout month hash")
    check(
        trial["extraMonths"] == sum(len(d["previous"]) for d in history + holdout),
        "extra months",
    )
    check(
        trial["contracts"] == {d["day"]: d["contract"] for d in history + holdout},
        "contracts",
    )
    result = swing.validate(frozen, holdout)
    by_date.update({b["day"]: (a, b) for a, b in pairwise([history[-1], *holdout])})
    paths = swing.tapes(
        holdout,
        fees,
        trial["multiplier"],
        {s: [frozen[s]["rule"]] for s in swing.SIDES},
        prior=frozen["priorMonth"],
    )
    for side in swing.SIDES:
        policy = result[side]
        check(all(trial[side][k] == v for k, v in policy.items()), side + " holdout")
        key = policy["rule"]
        rows = paths[side][key]
        check(swing.pair(rows) == policy["test"], "holdout sizing metrics")
        expected = (
            rows
            if policy["sizing"] == "fixed"
            else [swing.scale(r, r["dynamicLots"]) for r in rows]
        )
        check(policy["trades"] == expected, "holdout selected sizing")
        out.extend(audit_rows(trial, side, "roll", 0, pair_days, by_date, key, rows))
        if trial[side]["prior"] is not None:
            old_fees = {k: fees[k] for k in regime.DEFAULT}
            old = read(db, svc._area(symbol, risk), svc._target(report, old_fees, risk))
            check(
                trial[side]["prior"]
                == swing_cost.prior(
                    old[side]["roll"], side, old_fees, trial["multiplier"]
                ),
                "old cost attribution",
            )
    return out, compact(trial)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()
    targets = [p.resolve() for p in (args.csv, args.summary) if p]
    if len(set(targets)) != len(targets) or any(p.exists() for p in targets):
        parser.error("export paths must be distinct and new")
    rows = []
    summaries = {}
    db = sqlite3.connect(store.DB.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        db.execute("BEGIN")
        for symbol in learning_data.SYMBOLS:
            trades, model = reconstruct(db, symbol)
            rows.extend(trades)
            summaries[symbol] = model
            for side in swing.SIDES:
                policy = model[side]
                sizing = policy["sizing"]
                print(
                    symbol,
                    side,
                    sizing,
                    "rolling",
                    policy["roll"][sizing]["samples"],
                    policy["roll"][sizing]["net"],
                    "holdout",
                    policy["test"][sizing]["samples"],
                    policy["test"][sizing]["net"],
                    "passed",
                    policy["passed"],
                    flush=True,
                )
    finally:
        db.close()
    check(all(len(r) == len(HEADER) for r in rows), "CSV columns")
    check(
        len(rows) == len({(r[0], r[1], r[3], r[9]) for r in rows}), "duplicate signal"
    )
    if args.csv:
        with args.csv.open("x", encoding="utf-8-sig", newline="") as output:
            writer = csv.writer(output)
            writer.writerow(HEADER)
            writer.writerows(sorted(rows, key=lambda r: (r[9], r[0], r[1], r[3])))
    if args.summary:
        with args.summary.open("x", encoding="utf-8") as output:
            json.dump(summaries, output, ensure_ascii=False, allow_nan=False, indent=2)
            output.write("\n")


if __name__ == "__main__":
    main()
