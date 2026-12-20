"""Read-only attribution of the six rolling IM0 long windows.

The supplied CSV determines the original policies. No ranking, threshold
search, or test-pair bars are used. Prices and cumulative results are points.
"""

import argparse
import csv
import json
import sqlite3
import sys
from collections import defaultdict
from itertools import groupby, pairwise
from pathlib import Path
from statistics import fmean, median, quantiles

from . import cffex, intraday, regime, resonance, store, twoday

NUMERIC = {
    "模拟入场": "entry",
    "模拟退出": "exit",
    "初始止损": "initialStop",
    "初始目标": "initialTarget",
    "退出时止损": "stop",
    "退出时目标": "target",
    "毛点": "gross",
    "手续费": "fees",
    "滑点": "slippage",
    "净点": "net",
    "压力净点": "stress",
    "同入场仅到期退出净点": "fixed",
}
TEXT = {
    "月份合约": "contract",
    "参数": "rule",
    "信号时间": "time",
    "退出时间": "exitTime",
    "最长持有到": "due",
    "策略": "kind",
    "退出原因": "exitReason",
}
FEATURES = (
    "er15",
    "er60",
    "atr",
    "volumeRatio",
    "oiChange",
    "turn",
    "pullLong",
    "offset",
)


def read_entries(stream):
    rows = []
    for r in csv.DictReader(stream):
        if (r["品种"], r["方向"], r["区间"]) != ("IM0", "多", "滚动"):
            continue
        rows.append(
            {
                "fold": int(r["窗口"]),
                "minutes": int(r["持有分钟"]),
                **{k: r[c] for c, k in TEXT.items()},
                **{k: float(r[c]) for c, k in NUMERIC.items()},
            }
        )
    return sorted(rows, key=lambda r: r["time"])


def entry_features(prefix):
    """Only the 60 closed bars up to and including the signal are visible."""
    if len(prefix) < 60 or len(intraday._segments(prefix[-60:])) != 1:
        raise ValueError("信号前须有连续 60 根已收盘分钟线")
    f = resonance.features(prefix[-60:])
    if not f:
        raise ValueError("信号时刻无成交")

    def efficiency(n):
        bars = prefix[-n:]
        path = [bars[0]["open"], *(b["close"] for b in bars)]
        length = sum(abs(b - a) for a, b in pairwise(path))
        return abs(path[-1] - path[0]) / length if length else 0.0

    base = fmean(r["volume"] for r in prefix[-20:-5])
    return {
        "er15": efficiency(15),
        "er60": efficiency(60),
        "volumeRatio": fmean(r["volume"] for r in prefix[-5:]) / base if base else None,
        "oiChange": prefix[-1]["oi"] - prefix[-6]["oi"],
        **{k: f[k] for k in ("atr", "turn", "pullLong", "offset")},
    }


def reproduce(history, rows):
    """Verify all fills, including non-winners, using each fold's original rule."""
    count = resonance.FOLDS * resonance.FOLD
    dates = [d["day"] for d in history]
    if len(dates) != count or dates != twoday.sessions("CFFEX", dates[-1], count):
        raise ValueError("需要六轮连续完整滚动交易日")
    bars = []
    contracts = {}
    for day in history:
        code = day["contract"]
        if not cffex.MONTH.fullmatch(code) or not code.startswith("IM"):
            raise ValueError("月份合约不匹配")
        if len(day["bars"]) != 240 or any(
            b["time"][:10] != day["day"] for b in day["bars"]
        ):
            raise ValueError("日内分钟数据不完整")
        contracts[day["day"]] = code
        bars.extend(day["bars"])
    policies = {}
    for row in rows:
        fold, key = row["fold"], row["rule"]
        if key not in resonance.RULES or policies.setdefault(fold, key) != key:
            raise ValueError("同一轮的规则无效或不一致")
    if set(policies) != set(range(1, resonance.FOLDS + 1)):
        raise ValueError("原流水需包含六轮滚动规则")
    tapes, _ = resonance.tapes(
        bars, dates, regime.DEFAULT, {"long": set(policies.values()), "short": []}
    )
    loc = {b["time"]: i for i, b in enumerate(bars)}
    expected = []
    for fold, key in sorted(policies.items()):
        window = dates[(fold - 1) * resonance.FOLD : fold * resonance.FOLD]
        for trade in regime._slice(tapes["long"][key], window):
            end = bars[loc[trade["due"]]]
            if not end["volume"]:
                raise ValueError("到期对照无成交")
            fixed = regime.trade(
                "long",
                trade["entry"],
                end["close"],
                trade["time"],
                trade["kind"],
                regime.DEFAULT,
            )
            expected.append(
                {
                    **trade,
                    "fold": fold,
                    "contract": contracts[trade["time"][:10]],
                    "fixed": fixed["net"],
                    "minutes": loc[trade["exitTime"]] - loc[trade["time"]],
                }
            )
    if len(expected) != len(rows):
        raise ValueError("原流水有缺失或重复")
    result = []
    for trade, row in zip(expected, rows, strict=True):
        if any(
            trade[k] != row.get(k)
            for k in ("fold", "minutes", *NUMERIC.values(), *TEXT.values())
        ):
            raise ValueError(f"{trade['time']} 无法复现原始成交")
        stop = loc[trade["time"]] + 1
        visible = entry_features(bars[stop - 60 : stop])
        result.append(
            {
                **row,
                **visible,
                "session": "上午" if trade["time"][11:13] < "12" else "下午",
            }
        )
    return result


def equity(rows):
    """Closed-trade curve starting at zero, with one-based trade numbers."""
    curve = []
    total = peak = depth = 0.0
    high = top = bottom = 0
    previous = ""
    for i, r in enumerate(rows, 1):
        if not previous <= r["time"] < r["exitTime"]:
            raise ValueError("交易时间乱序或持仓重叠")
        previous = r["exitTime"]
        total = round(total + r["net"], 8)
        if total >= peak:
            peak, high = total, i
        dd = round(peak - total, 8)
        if dd > depth:
            top, bottom, depth = high, i, dd
        curve.append({**r, "number": i, "equity": total, "drawdown": dd})
    recovery = next((r["number"] for r in curve[bottom:] if r["drawdown"] == 0), None)
    episodes = []
    for loss, group in groupby(curve, key=lambda r: r["net"] < 0):
        if loss:
            run = list(group)
            episodes.append(
                {
                    "first": run[0]["number"],
                    "last": run[-1]["number"],
                    "count": len(run),
                    "net": round(sum(r["net"] for r in run), 8),
                }
            )
    longest = max((r["count"] for r in episodes), default=0)
    return curve, {
        "depth": depth,
        "peak": top,
        "bottom": bottom,
        "recovery": recovery if depth else None,
        "longest": [r for r in episodes if r["count"] == longest],
    }


def _stats(rows):
    wins = [r["net"] for r in rows if r["net"] > 0]
    losses = [r["net"] for r in rows if r["net"] < 0]
    return {
        "n": len(rows),
        "wins": len(wins),
        "losses": len(losses),
        "won": round(sum(wins), 8),
        "lost": round(sum(losses), 8),
        "net": round(sum(r["net"] for r in rows), 8),
        "mean": round(fmean(r["net"] for r in rows), 8) if rows else None,
    }


def _quartiles(values):
    xs = [x for x in values if x is not None]
    if not xs:
        return None
    q = quantiles(xs, n=4, method="inclusive") if len(xs) > 1 else xs * 3
    return [round(v, 5) for v in q]


def profile(rows):
    curve, risk = equity(rows)
    output = {**_stats(rows), "risk": risk, "days": len({r["time"][:10] for r in rows})}
    daily = defaultdict(float)
    for r in rows:
        daily[r["time"][:10]] += r["net"]
    output["winningDays"] = sum(round(v, 8) > 0 for v in daily.values())
    output["topDays"] = {
        d: round(v, 8)
        for d, v in sorted(daily.items(), key=lambda item: -item[1])[:3]
        if v > 0
    }
    output["withoutTopDays"] = round(output["net"] - sum(output["topDays"].values()), 8)
    for field in ("fold", "session", "kind", "rule", "exitReason"):
        groups = defaultdict(list)
        for r in rows:
            groups[r[field]].append(r)
        output[field] = {k: _stats(g) for k, g in groups.items()}
    winners = sorted([r for r in curve if r["net"] > 0], key=lambda r: -r["net"])
    output["concentration"] = {}
    for n in (1, 3, 5, 10):
        amount = sum(r["net"] for r in winners[:n])
        output["concentration"][n] = {
            "amount": round(amount, 8),
            "share": round(amount / output["won"], 6) if winners else None,
            "remaining": round(output["net"] - amount, 8),
        }
    for label, positive in [("positive", True), ("nonpositive", False)]:
        group = [r for r in rows if (r["net"] > 0) == positive]
        output[label] = {
            **_stats(group),
            "features": {k: _quartiles(r[k] for r in group) for k in FEATURES},
            "median": median(r["net"] for r in group) if group else None,
        }
    return output


def write_curve(rows, stream):
    fields = {
        "序号": "number",
        "窗口": "fold",
        **TEXT,
        "持有分钟": "minutes",
        "时段": "session",
        "ER15": "er15",
        "ER60": "er60",
        "ATR14": "atr",
        "5分钟量比": "volumeRatio",
        "5分钟持仓变化": "oiChange",
        "末分钟变动ATR": "turn",
        "回调ATR": "pullLong",
        "均值偏离ATR": "offset",
        **NUMERIC,
        "累计净点": "equity",
        "距前高点数": "drawdown",
    }
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(fields)
    curve, _ = equity(rows)
    for r in curve:
        writer.writerow(
            [
                round(r[k], 8) if isinstance(r[k], float) else r[k]
                for k in fields.values()
            ]
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument(
        "--through", default="2026-12-16", help="Final rolling day, excluding holdout"
    )
    parser.add_argument("--database", type=Path, default=store.DB)
    parser.add_argument(
        "--curve",
        action="store_true",
        help="Print detailed realized equity CSV instead of JSON",
    )
    args = parser.parse_args()
    dates = twoday.sessions("CFFEX", args.through, resonance.FOLDS * resonance.FOLD)
    if not dates or dates[-1] != args.through:
        parser.error("滚动期末必须是交易日")
    with args.csv.open(encoding="utf-8-sig", newline="") as f:
        entries = read_entries(f)
    db = sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        query = "SELECT value FROM records WHERE area='learning_minutes/IM0' AND key BETWEEN ? AND ? ORDER BY key"
        history = [json.loads(r[0]) for r in db.execute(query, (dates[0], dates[-1]))]
    finally:
        db.close()
    if [d["day"] for d in history] != dates:
        raise ValueError("分钟缓存日期与指定回放区间不一致")
    rows = reproduce(history, entries)
    if args.curve:
        write_curve(rows, sys.stdout)
    else:
        print(json.dumps(profile(rows), ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
