"""Continuous five-year IH reference, independent of model fitting or alerts.

Run with python -B -m tests.ih_reference. A new CSV can be requested with
--csv. The original unlevered, gross benchmark and the CNY one-contract
simulation are separate measures. The signal close is not a causal fill.
"""

import argparse
import csv
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime
from itertools import pairwise
from math import fsum
from pathlib import Path

from quant import store, twoday
from quant.regime_service import ZONE
from quant.sentinel_learning import _digest
from tests.verify_ih import load, load_pair, near
from tests.verify_risk import check, read
from tests.verify_swing import prices, series

BASE = Path(__file__).resolve().parents[1] / "validation"
ARCHIVE = BASE / "ih-night-2026-12-18"
START = "2021-12-20"
END = "2026-12-18"
CAPITAL = 5_000_000


def history():
    trial = json.loads(ARCHIVE.with_suffix(".json").read_text(encoding="utf-8"))["IH0"]
    dates = twoday.sessions("CFFEX", END, 1212)
    check(dates[0] == START and trial["through"] == END, "five-year span")
    check(
        trial["multiplier"] == 300 and trial["capital"] == CAPITAL, "simulation units"
    )
    now = datetime.now(ZONE)
    with closing(
        sqlite3.connect(store.DB.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        data = load(db, dates[:-2], now)
        report = read(db, "sentinel_review", "IH0")["latest"]
        check(report["dates"] == dates[-2:], "final verification dates")
        data += load_pair(db, trial, report, now, data)
    check([d["day"] for d in data] == dates, "date coverage")
    check(
        _digest(
            [
                "IH0",
                trial["version"],
                trial["sourceVersion"],
                trial["fees"],
                data[:-242],
            ]
        )
        == trial["trainId"],
        "development archive",
    )
    check(
        _digest([trial["trainId"], data[-242:-2]]) == trial["independentId"],
        "independent archive",
    )
    check(
        _digest({r["day"]: r["contract"] for r in data}) == trial["contractsHash"],
        "monthly roll archive",
    )
    return data, trial


def ticket(previous, today, tomorrow, length, fees):
    """No filtering on fold membership, model selection, ex post return, or size."""
    code = previous["contract"]
    bars = series(today, code)
    morning = series(tomorrow, code)[:30]
    start = bars[-length - 1]
    end = bars[-1]
    first, last = morning[0], morning[-1]
    check(
        start["time"] == today["day"] + f" 14:{60 - length}:00"
        and end["time"] == today["day"] + " 15:00:00",
        "entry clocks",
    )
    check(
        first["time"] == tomorrow["day"] + " 09:31:00"
        and last["time"] == tomorrow["day"] + " 10:00:00",
        "exit clocks",
    )
    check(
        all(b["volume"] > 0 for b in (start, end, first, last)),
        "missing price observation",
    )
    entry, opening, exit_price = end["close"], first["open"], last["close"]
    change = round(entry - start["close"], 8)
    if not change:
        return None
    sign = 1 if change < 0 else -1
    gap = round(sign * (opening - entry), 8)
    after = round(sign * (exit_price - opening), 8)
    cash = prices(entry, exit_price, sign, fees, 300, True)
    near((gap + after) * 300, cash["gross"], "split P&L")
    pct = sign * (exit_price / entry - 1) * 100
    near(cash["gross"] / entry / 300 * 100, pct, "simple return")
    item = {
        "回看分钟": length,
        "方向": "多" if sign > 0 else "空",
        "前一交易日": previous["day"],
        "前日已知月份": code,
        "该月到期日": previous["expiry"],
        "信号日收盘主连": today["contract"],
        "退出日收盘主连": tomorrow["contract"],
        "基准时刻": start["time"],
        "基准收盘": start["close"],
        "信号涨跌点": change,
        "信号时间": end["time"],
        "模拟入场": entry,
        "次交易日开盘": opening,
        "退出时间": last["time"],
        "模拟退出": exit_price,
        "有向跳空点": gap,
        "隔夜跳空元": round(gap * 300, 8),
        "次开至退出元": round(after * 300, 8),
        "单笔有向毛收益百分比": pct,
        "毛利元": round(cash["gross"], 8),
        "手续费元": round(cash["fees"], 8),
        "滑点元": round(cash["slippage"], 8),
        "净利元": round(cash["net"], 8),
        "压力手续费元": round(cash["stressFees"], 8),
        "压力滑点元": round(cash["stressSlippage"], 8),
        "压力净利元": round(cash["stress"], 8),
    }
    # Worst ordering of favorable/adverse intraminute excursions, as in the
    # fixed-size control. Both scenarios mark liquidation in the same month.
    path = []
    for b in morning:
        if b["volume"]:
            path.extend((b["high"], b["low"]) if sign == 1 else (b["low"], b["high"]))
    path.append(exit_price)
    marks = [prices(entry, p, sign, fees, 300, True) for p in path]
    for key, prefix in (("net", ""), ("stress", "压力")):
        best = worst = drop = peak = 0.0
        for m in marks:
            best = max(best, m[key])
            worst = min(worst, m[key])
            if best - m[key] > drop:
                drop, peak = best - m[key], best
        for label, value in (
            ("最佳浮动净元", best),
            ("最差浮动净元", worst),
            ("持仓内回撤元", drop),
            ("回撤起点净元", peak),
        ):
            item[prefix + label] = round(value, 8)
    return item


def partition(dates, trial):
    """Tag segments only after reconstructing the continuous signal series."""
    bounds = [360 + 610 * n // 8 for n in range(9)]
    tags = {d: "初始训练" for d in dates[:360]}
    for i, (left, right) in enumerate(pairwise(bounds), 1):
        for side in ("long", "short"):
            fold = trial[side]["folds"][i - 1]
            check(
                [dates[left], dates[right - 1]] == [fold["start"], fold["end"]],
                "fold index",
            )
        tags.update({d: f"滚动{i}" for d in dates[left:right]})
    tags.update({d: "独立" for d in dates[-242:-2]})
    tags.update({d: "末两日" for d in dates[-2:]})
    return tags


def overlap(items, dates, trial):
    """Reconcile every comparable row against the separate windowed export."""
    tags = partition(dates, trial)
    with ARCHIVE.with_suffix(".csv").open(encoding="utf-8-sig", newline="") as stream:
        stored = {
            (int(r["信号回看分钟"]), r["信号时间"]): r
            for r in csv.DictReader(stream)
            if r["组别"] in ("original15", "original30")
        }
    for row in items:
        a, b = tags[row["信号时间"][:10]], tags[row["退出时间"][:10]]
        row["原回放区间"] = a if a == b else a + "→" + b
        key = (row["回看分钟"], row["信号时间"])
        if a != b or a == "初始训练":
            check(key not in stored, "old archive should have purged this pair")
            continue
        ref = stored.pop(key)
        check(
            a == ref["区间"] + (ref["窗口"] if a.startswith("滚动") else ""),
            "mismatched subset",
        )
        for k in (
            "方向",
            "前一交易日",
            "前日已知月份",
            "该月到期日",
            "退出时间",
            "退出日收盘主连",
            "信号日收盘主连",
        ):
            check(row[k] == ref[k], "month or date difference")
        for k in (
            "模拟入场",
            "信号涨跌点",
            "次交易日开盘",
            "模拟退出",
            "单笔有向毛收益百分比",
        ):
            near(row[k], float(ref[k]), k)
        for k in (
            "隔夜跳空元",
            "次开至退出元",
            "毛利元",
            "手续费元",
            "滑点元",
            "净利元",
            "压力净利元",
            "持仓内回撤元",
            "压力持仓内回撤元",
        ):
            near(row[k], float(ref["固定" + k]), k)
    check(not stored, "missing reference observations")


def curve(book, scenario, omit=()):
    prefix = "压力" if scenario else ""
    equity = peak = drawdown = percent = 0.0
    for r in book:
        if r["退出时间"][:10] not in omit:
            prior_loss = peak - equity - r[prefix + "最差浮动净元"]
            reversal = r[prefix + "持仓内回撤元"]
            drawdown = max(drawdown, prior_loss, reversal)
            percent = max(
                percent,
                100 * prior_loss / (CAPITAL + peak),
                100 * reversal / (CAPITAL + equity + r[prefix + "回撤起点净元"]),
            )
            peak = max(peak, equity + r[prefix + "最佳浮动净元"])
            equity += r[prefix + "净利元"]
        r[scenario + "累计净利元"] = round(equity, 8)
        r[scenario + "累计最大回撤元"] = round(drawdown, 8)
        r[scenario + "累计最大回撤率百分比"] = round(percent, 8)
    return round(equity, 2), round(drawdown, 2), round(percent, 4)


def summarize(records, length, dual):
    group = f"{length}分钟" + ("多空" if dual else "多头")
    book = [
        {"组别": group, **r}
        for r in records
        if r["回看分钟"] == length and (dual or r["方向"] == "多")
    ]
    daily = {r["退出时间"][:10]: r["压力净利元"] for r in book}
    check(len(daily) == len(book), "multiple exits in a trading day")
    best = sorted(daily, key=lambda d: (-daily[d], d))[:3]
    total = peak = drawdown = 0.0
    for r in book:
        r["压力前三日"] = int(r["退出时间"][:10] in best)
        total += r["单笔有向毛收益百分比"]
        peak = max(peak, total)
        drawdown = max(drawdown, peak - total)
        r["累计毛单利百分比"] = total
        r["毛单利退出时累计最大回撤百分点"] = drawdown
    net = curve(book, "")
    stress = curve(book, "压力")
    reduced = curve(book, "压力去前三日", best)
    near(total, fsum(r["单笔有向毛收益百分比"] for r in book), "gross sum")
    near(
        reduced[0],
        fsum(daily.values()) - sum(daily[d] for d in best),
        "trim sum",
        0.00501,
    )
    print(
        group,
        len(book),
        "毛单利及最大回撤百分点",
        round(total, 6),
        round(drawdown, 6),
        "净、压力、去三日（元、回撤元、%）",
        net,
        stress,
        reduced,
    )
    print(
        "金额合计",
        {
            k: round(fsum(x[k] for x in book), 2)
            for k in (
                "隔夜跳空元",
                "次开至退出元",
                "毛利元",
                "手续费元",
                "滑点元",
                "净利元",
            )
        },
    )
    print("压力前三日", [(d, round(daily[d], 2)) for d in best])
    for extreme in (min, max):
        r = extreme(book, key=lambda x: x["有向跳空点"])
        print(
            "跳空",
            *(
                r[k]
                for k in (
                    "方向",
                    "前日已知月份",
                    "信号时间",
                    "模拟入场",
                    "次交易日开盘",
                    "退出时间",
                    "模拟退出",
                    "有向跳空点",
                    "净利元",
                )
            ),
        )
    for label, predicate in {
        "初始训练": lambda v: v == "初始训练",
        "跨区间": lambda v: "→" in v,
        "原回放": lambda v: v != "初始训练" and "→" not in v,
    }.items():
        subset = [r for r in book if predicate(r["原回放区间"])]
        print(label, len(subset), round(fsum(x["净利元"] for x in subset), 2))
    return book


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path)
    args = parser.parse_args()
    data, trial = history()
    signals = []
    skips = Counter()
    for a, b, c in zip(data, data[1:], data[2:]):
        if c["day"] > a["expiry"]:
            skips["到期"] += 1
            continue
        for length in (15, 30):
            row = ticket(a, b, c, length, trial["fees"])
            if row:
                signals.append(row)
            else:
                skips[f"{length}分钟持平"] += 1
    print("未交易", skips)
    overlap(signals, [r["day"] for r in data], trial)
    rows = []
    for length in (15, 30):
        for dual in (False, True):
            rows.extend(summarize(signals, length, dual))
    if args.csv:
        with args.csv.open("x", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    main()
