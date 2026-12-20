"""Offline attribution for the archived IH0 swing-1 night benchmark only.

Run with python -m tests.ih_attribution. No data imports, updates or retraining.
"""

import csv
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from itertools import pairwise
from math import isclose
from pathlib import Path

from quant import risk, store, swing
from quant.sentinel_learning import _digest
from tests.verify_risk import check, read
from tests.verify_swing import HEADER, PLANS, audit_rows, enrich, series

ROOT = Path(__file__).resolve().parents[1] / "validation"
SOURCE = ROOT / "swing-2026-12-18.csv"
OUTPUT = ROOT / "ih-attribution-2026-12-20.csv"
TRAIN_ID = "837cc2aab85624186b6f7135fb34622379539b7f514d1c4ac11a301c75dbca68"
FIRST, LAST = "2023-12-19", "2026-12-16"
SIZES = {"固定": "fixed", "动态": "dynamic"}
DIRECTIONS = {"多": "long", "空": "short"}


def archive():
    """Read the development period and its frozen choices, never the holdout."""
    with closing(
        sqlite3.connect(store.DB.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        run = read(db, "swing_frozen", TRAIN_ID)
        check(
            run["version"] == swing.VERSION == "swing-1" and run["symbol"] == "IH0",
            "wrong run",
        )
        rows = db.execute(
            "SELECT value FROM records WHERE area='learning_minutes/IH0' AND key BETWEEN ? AND ? ORDER BY key",
            (FIRST, LAST),
        )
        history = enrich(
            db,
            "IH0",
            [json.loads(v) for (v,) in rows],
            datetime.fromisoformat(LAST + "T15:01:00+08:00"),
        )
    check(
        len(history) == 725
        and history[0]["day"] == FIRST
        and history[-1]["day"] == LAST,
        "date range",
    )
    check(
        _digest(["IH0", "swing-1", run["fees"], history]) == run["trainId"] == TRAIN_ID,
        "history changed",
    )
    return run, history


def verified(run, history):
    with SOURCE.open(encoding="utf-8-sig", newline="") as source:
        data = csv.DictReader(source)
        check(data.fieldnames == HEADER, "wrong swing ledger")
        records = [
            r
            for r in data
            if r["品种"] == "IH0" and r["区间"] == "滚动" and r["组别"] == "night"
        ]
    check(len(records) == 385, "wrong row count")
    # Recreate only the frozen night choices and cross-check all ledger columns
    # against a second pass through the raw minute bars, including early exits.
    keys = {s: {f["choices"]["night"] for f in run[s]["folds"]} for s in swing.SIDES}
    tapes = swing.tapes(history, run["fees"], run["multiplier"], keys)
    dates = [h["day"] for h in history]
    lookup = {b["day"]: (a, b) for a, b in pairwise(history)}
    for direction, side in DIRECTIONS.items():
        combined = []
        check(len(run[side]["folds"]) == 8, "window count")
        for n, fold in enumerate(run[side]["folds"], 1):
            key = fold["choices"]["night"]
            days = [d for d in dates if fold["start"] <= d <= fold["end"]]
            rows = swing.window(tapes[side][key], days)
            check(swing.pair(rows) == fold["night"], "window metrics")
            ref = audit_rows(run, side, "night", n, days, lookup, key, rows)
            actual = [
                r for r in records if r["方向"] == direction and r["窗口"] == str(n)
            ]
            for trade, expected in zip(actual, ref, strict=True):
                for col, value in zip(HEADER, expected, strict=True):
                    check(
                        trade[col] == str(value), f"{trade['信号时间']} {col} mismatch"
                    )
            combined.extend(rows)
        check(swing.pair(combined) == run[side]["night"], "rolling metrics")
    return records


def interval(start, end):
    if start == end:
        return "平今早退"
    day = date.fromisoformat(start) + timedelta(days=1)
    finish = date.fromisoformat(end)
    check(day <= finish, "negative holding period")
    if day == finish:
        return "连续日"
    while day < finish:
        if day.weekday() < 5:
            return "含工作日休市"
        day += timedelta(days=1)
    return "纯周末"


def split(row, days):
    """Extract path legs in signed points. Stop shortfall and cap are memo items."""
    start, end = row["信号时间"][:10], row["退出时间"][:10]
    code = row["前日已知月份"]
    bars = series(days[start], code)
    plan = swing.RULES[row["参数"]][0]
    idx = PLANS[plan][0]
    feature = risk.features(bars[idx - 60 : idx])
    check(
        feature["time"] == row["信号时间"] and bars[-1]["time"] == start + " 15:00:00",
        "time labels",
    )
    entry, fill = float(row["模拟入场"]), float(row["模拟退出"])
    sign = 1 if row["方向"] == "多" else -1
    held = start != end
    check(held == (row["平仓类别"] == "平昨"), "close mismatch")
    item = {
        "start": start,
        "end": end,
        "code": code,
        "interval": interval(start, end),
        "held": held,
        "direction": row["方向"],
        "rule": row["参数"],
        "stamp": row["信号时间"],
        "exit": row["退出时间"],
        "reason": row["退出原因"],
        "fold": row["窗口"],
        "entry": entry,
        "fill": fill,
        "move": feature["points"][-1],
        "atr": feature["atr"],
        "efficiency": feature["efficiency"],
        "volume": feature["volumeRatio"],
        "volatility": feature["volatility"],
        "to_close": 0.0,
        "gap": 0.0,
        "after": 0.0,
        "early": 0.0,
        "penalty": 0.0,
        "cap": 0.0,
        "close": None,
        "opening": None,
        "stop": float(row["退出时止损"]),
        "target": float(row["止盈"]),
    }
    if held:
        first = series(days[end], code)[0]
        check(
            first["time"] == end + " 09:31:00" and first["volume"] > 0,
            "opening print unavailable",
        )
        close, opening = bars[-1]["close"], first["open"]
        item.update(
            close=close,
            opening=opening,
            to_close=sign * (close - entry),
            gap=sign * (opening - close),
            after=sign * (fill - opening),
        )
        if row["退出原因"] == "跳空止损":
            check(
                row["退出时间"] == first["time"] and opening == fill,
                "not an opening stop",
            )
            item["penalty"] = sign * (opening - item["stop"])
        if sign * (opening - item["target"]) >= 0:
            check(
                row["退出时间"] == first["time"] and fill == item["target"],
                "profit target",
            )
            item["cap"] = item["after"]
    else:
        item["early"] = sign * (fill - entry)
    check(item["penalty"] <= 0 and item["cap"] <= 0, "gap adjustments")
    return item


LEGS = ("to_close", "gap", "after", "early")
MEMOS = ("penalty", "cap")
MONEY = {
    "gross": "毛利元",
    "fees": "手续费元",
    "slip": "滑点元",
    "net": "净利元",
    "stress_fees": "压力手续费元",
    "stress_slip": "压力滑点元",
    "stress": "压力净利元",
}


def priced(item, row, size):
    lots = int(row[size + "手数"])
    unit = lots * int(row["每点元"])
    cash = {k: round(item[k] * unit, 6) for k in LEGS + MEMOS}
    cash.update({k: float(row[size + value]) for k, value in MONEY.items()})
    for amount, key in (
        (sum(cash[k] for k in LEGS), "gross"),
        (cash["gross"] - cash["fees"] - cash["slip"], "net"),
        (cash["gross"] - cash["stress_fees"] - cash["stress_slip"], "stress"),
    ):
        check(
            isclose(amount, cash[key], rel_tol=0, abs_tol=1e-6),
            f"{row['信号时间']} {key}",
        )
    return dict(item, gap_points=round(item["gap"], 8), lots=lots, size=size, **cash)


def books():
    run, history = archive()
    days = {h["day"]: h for h in history}
    result = defaultdict(list)
    for row in verified(run, history):
        item = split(row, days)
        for size in SIZES:
            result[row["方向"], size].append(priced(item, row, size))
    return run, result


DETAIL = {
    "stamp": "信号时间",
    "exit": "退出时间",
    "code": "实际月份",
    "rule": "冻结参数",
    "lots": "逐笔手数",
    "interval": "跨日类别",
    "reason": "退出原因",
    "entry": "模拟入场",
    "close": "入场日收盘",
    "opening": "次交易日开盘",
    "stop": "退出时止损",
    "target": "止盈",
    "fill": "模拟退出",
    "gap_points": "有向跳空点",
    "move": "信号前60分钟涨跌点",
    "atr": "ATR14",
    "efficiency": "趋势效率",
    "volume": "量比",
    "volatility": "ATR短长比",
}
CASH = {
    "to_close": "入场至当日收盘元",
    "gap": "隔夜跳空元",
    "after": "次开至退出元",
    "early": "平今早退毛利元",
    **MONEY,
    "penalty": "备查跳空止损相对止损价差元",
    "cap": "备查止盈封顶相对开盘价差元",
}


def total(rows, key):
    return round(sum(r[key] for r in rows), 6) or 0


def group(rows, key):
    result = defaultdict(list)
    for r in rows:
        result[r[key]].append(r)
    return result


def detail(rows, key):
    def render(row):
        value = row[key]
        if value is None or (key == "gap_points" and not row["held"]):
            return "—"
        return str(round(value, 8) if isinstance(value, float) else value)

    return " / ".join(render(r) for r in rows)


def daily(rows, stats):
    events = group(rows, "end")

    def ranks(key):
        order = sorted(events, key=lambda d: (-total(events[d], key), d))
        return {day: rank for rank, day in enumerate(order, 1)}

    ordinary, stress = ranks("net"), ranks("stress")
    check(len(events) == stats["activeDays"], "exit dates")
    for key in ("gross", "fees", "slippage", "net", "stress"):
        actual = total(rows, "slip" if key == "slippage" else key)
        check(isclose(actual, stats[key], abs_tol=1e-6, rel_tol=0), key)
    outside = [r for r in rows if stress[r["end"]] > 3]
    check(
        isclose(total(outside, "stress"), stats["exBest3"], abs_tol=1e-6, rel_tol=0),
        "stress concentration",
    )
    records = []
    for day, fills in sorted(events.items()):
        fills.sort(key=lambda r: r["exit"])
        early = [r for r in fills if not r["held"]]
        carried = [r for r in fills if r["held"]]
        check(len(early) <= 1 and len(carried) <= 1, "duplicate entry")
        records.append(
            {
                "退出日": day,
                "方向": fills[0]["direction"],
                "仓位": fills[0]["size"],
                "窗口": fills[0]["fold"],
                "笔数": len(fills),
                "手数": total(fills, "lots"),
                "平昨笔数": len(carried),
                "平今笔数": len(early),
                "日净利排名": ordinary[day],
                "压力日净利排名": stress[day],
                **{name: total(fills, key) for key, name in CASH.items()},
                "平昨净利元": total(carried, "net"),
                "平今净利元": total(early, "net"),
                "平今手续费元": total(early, "fees"),
                "平今滑点元": total(early, "slip"),
                **{name: detail(fills, key) for key, name in DETAIL.items()},
            }
        )
    return records


def describe(rows, stats):
    """Print report cross-checks without changing the original trade population."""
    from statistics import median

    key = rows[0]["direction"] + rows[0]["size"]
    dates = group(rows, "end")
    top = sorted(dates, key=lambda d: -total(dates[d], "net"))[:3]
    best = [r for d in top for r in dates[d]]
    wins = sum(max(0, total(g, "net")) for g in dates.values())
    print(key, f"{len(rows)} 笔 {len(dates)} 个退出日，前三日 {', '.join(top)}")
    print(
        "前三日占盈利日合计",
        f"{total(best, 'net') / wins:.2%}",
        "去前三日净额",
        round(total(rows, "net") - total(best, "net"), 2),
        "压力去前三日",
        round(stats["exBest3"], 2),
    )
    sections = {
        "合计": rows,
        "前三日": best,
        "跨日": [r for r in rows if r["held"]],
        **group(rows, "interval"),
        "顺势": [r for r in rows if "-trend-" in r["rule"]],
        "反转": [r for r in rows if "-fade-" in r["rule"]],
        "盈利": [r for r in rows if r["net"] > 0],
        "亏损": [r for r in rows if r["net"] < 0],
        "开盘止损": [r for r in rows if r["reason"] == "跳空止损"],
        "开盘封顶": [r for r in rows if r["cap"] < 0],
    }
    print(
        "类别 笔数 手数", *CASH.values(), "入场特征中位数（ATR14、效率、量比、短长比）"
    )
    for name, selected in sections.items():
        print(
            name,
            len(selected),
            total(selected, "lots"),
            *(total(selected, k) for k in CASH),
            *(
                round(median(r[k] for r in selected), 3)
                for k in ("atr", "efficiency", "volume", "volatility")
            ),
        )


def main():
    run, by_book = books()
    output = []
    for direction, side in DIRECTIONS.items():
        for size, plan in SIZES.items():
            rows = by_book[direction, size]
            stats = run[side]["night"][plan]
            output.extend(daily(rows, stats))
            describe(rows, stats)
    with OUTPUT.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=list(output[0]))
        writer.writeheader()
        writer.writerows(output)
    print(f"已核对 {len(HEADER)} 列，导出 {len(output)} 行至 {OUTPUT}")


if __name__ == "__main__":
    main()
