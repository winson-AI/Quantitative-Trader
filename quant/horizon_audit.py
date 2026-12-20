"""Reprice the same rolling five-minute entries at fixed intraday exits.

No tuning, holdout, or account state. Longer trades may overlap, so totals
describe events only and deliberately omit portfolio-return statistics.
"""

import argparse
import csv
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

from . import cffex, intraday, learning_data, regime, sentinel_review, store, twoday

HORIZONS = (5, 15, 30, 60)
DAYS = regime.FOLDS * regime.FOLD
FIELDS = ("entry", "exit", "gross", "fees", "slippage", "net", "stress")
LABELS = {"long": "多", "short": "空"}
STATS = (
    "samples",
    "correct",
    "wins",
    "gross",
    "fees",
    "slippage",
    "net",
    "mean",
    "stress",
)


def _rolling_days(symbol, history):
    if symbol not in learning_data.SYMBOLS or len(history) not in (
        DAYS,
        regime.DEVELOP,
    ):
        raise ValueError("需要指定主连的完整滚动区间")
    days = history[-DAYS:]
    dates = [d["day"] for d in days]
    if dates != twoday.sessions("CFFEX", dates[-1], DAYS):
        raise ValueError("滚动日期不连续")
    for d in days:
        code = d["contract"]
        if not cffex.MONTH.fullmatch(code) or code[:2] != symbol[:2]:
            raise ValueError("历史月份合约与主连不符")
    return days, dates


def _index(days):
    """Map only eligible signal times. Prefix and exits stay in one session."""
    index = {}
    for d in days:
        bars, day = d["bars"], d["day"]
        if len(bars) != 240:
            raise ValueError(f"{day} 分钟数据不完整")
        sentinel_review._window(bars, [day], day + " 15:00:00")
        for seg in intraday._segments(bars):
            for i in range(19, len(seg) - 5, 5):
                if seg[i]["volume"] and seg[i + 1]["volume"] and seg[i + 5]["volume"]:
                    index[seg[i]["time"]] = (seg, i)
    return index


def _group(buckets):
    def stats(key):
        summary = regime.metrics(buckets[key])
        return {k: summary[k] for k in STATS}

    return {
        "full": stats(0),
        "common": {str(h): stats(h) for h in HORIZONS},
    }


def summarize(symbol, history, rows, fees):
    """Audit one symbol. Supply 60 rolling days or 120 development days from
    learning_data.history and the original five-fold regime.trade records.
    Optional row fields contract and fold (1-based) are cross-checked.
    """
    fees = regime.validate_fees(fees)
    days, dates = _rolling_days(symbol, history)
    index = _index(days)
    metadata = {
        d["day"]: (i // regime.FOLD + 1, d["contract"]) for i, d in enumerate(days)
    }
    groups = defaultdict(lambda: defaultdict(list))
    seen = set()
    for r in rows:
        t, side = r["time"], r["side"]
        if t in seen or t not in index:
            raise ValueError(f"{symbol} {t} 重复或不在有效滚动信号网格")
        seen.add(t)
        fold, contract = metadata[t[:10]]
        if r.get("contract", contract) != contract or r.get("fold", fold) != fold:
            raise ValueError(f"{symbol} {t} 合约或窗口不一致")
        seg, i = index[t]
        entry = seg[i + 1]["open"]
        original = regime.trade(side, entry, seg[i + 5]["close"], t, r["kind"], fees)
        if any(original[k] != r.get(k) for k in FIELDS):
            raise ValueError(f"{symbol} {t} 五分钟价格或成本无法复现")
        buckets = (groups[side, 0], groups[side, fold])
        for bucket in buckets:
            bucket[0].append(original)
        if i + max(HORIZONS) >= len(seg) or not all(
            seg[i + h]["volume"] for h in HORIZONS
        ):
            continue
        for h in HORIZONS:
            trade = (
                original
                if h == 5
                else regime.trade(side, entry, seg[i + h]["close"], t, r["kind"], fees)
            )
            for bucket in buckets:
                bucket[h].append(trade)

    result = {"symbol": symbol, "start": dates[0], "end": dates[-1], "fees": fees}
    for side in regime.SIDES:
        result[side] = {
            **_group(groups[side, 0]),
            "folds": [
                {
                    "fold": n,
                    "start": dates[(n - 1) * regime.FOLD],
                    "end": dates[n * regime.FOLD - 1],
                    **_group(groups[side, n]),
                }
                for n in range(1, regime.FOLDS + 1)
            ],
        }
    return result


def from_trial(symbol, history, frozen):
    """Reuse the original five policies on each side. Never call a selector."""
    days, dates = _rolling_days(symbol, history)
    if frozen["end"] != dates[-1] or frozen.get("symbol", symbol) != symbol:
        raise ValueError("滚动历史与冻结模型不匹配")
    fees = frozen["fees"]
    obs = regime.observations([b for day in days for b in day["bars"]], dates)
    rows = []
    for side in regime.SIDES:
        sections = frozen[side]["folds"]
        if len(sections) != regime.FOLDS:
            raise ValueError("缺少滚动验证窗口")
        for i, fold in enumerate(sections):
            start, end = dates[i * regime.FOLD], dates[(i + 1) * regime.FOLD - 1]
            if (fold["start"], fold["end"]) != (start, end):
                raise ValueError("滚动验证日期不一致")
            key = fold["rule"]
            subset = [r for r in obs if start <= r[0][:10] <= end]
            _, tapes = regime._tapes(subset, side, fees, [key])
            if regime.metrics(tapes[key]) != fold["stats"]:
                raise ValueError("冻结模型无法复现原滚动验证")
            rows.extend(tapes[key])
    return summarize(symbol, days, rows, fees)


def read_rolling(source):
    """Read the CSV exported by tests.verify_regime, excluding its test pair."""
    rows = defaultdict(list)
    sides = {v: k for k, v in LABELS.items()}
    columns = (
        "次分钟开盘",
        "第五分钟收盘",
        "毛点数",
        "手续费点",
        "滑点",
        "净点数",
        "压力净点数",
    )
    for r in csv.DictReader(source):
        if r["区间"] == "留出":
            continue
        if r["区间"] != "滚动" or r["主连"] not in learning_data.SYMBOLS:
            raise ValueError("滚动流水标识无效")
        rows[r["主连"]].append(
            {
                "contract": r["月份合约"],
                "fold": int(r["阶段"]),
                "time": r["信号时间（北京时间）"],
                "side": sides[r["方向"]],
                "kind": r["策略"],
                **{k: float(r[c]) for k, c in zip(FIELDS, columns, strict=True)},
            }
        )
    return rows


def write_summary(reports, destination):
    writer = csv.writer(destination, lineterminator="\n")
    writer.writerow(
        [
            "主连",
            "方向",
            "窗口",
            "首日",
            "末日",
            "样本",
            "分钟",
            "笔数",
            "毛胜",
            "净胜",
            "毛点",
            "手续费点",
            "滑点",
            "净点",
            "每笔净点",
            "压力净点",
        ]
    )
    for report in reports:
        for side, label in LABELS.items():
            data = report[side]
            for group in [
                {
                    "fold": "合计",
                    "start": report["start"],
                    "end": report["end"],
                    **data,
                },
                *data["folds"],
            ]:
                prefix = [
                    report["symbol"],
                    label,
                    group["fold"],
                    group["start"],
                    group["end"],
                ]
                for horizon, stats in [
                    ("全量", group["full"]),
                    *group["common"].items(),
                ]:
                    cohort, h = ("全量", 5) if horizon == "全量" else ("交集", horizon)
                    writer.writerow([*prefix, cohort, h, *(stats[k] for k in STATS)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument(
        "--through", required=True, help="Last rolling date, excluding the test pair"
    )
    parser.add_argument("--database", type=Path, default=store.DB)
    args = parser.parse_args()
    dates = twoday.sessions("CFFEX", args.through, DAYS)
    if not dates or dates[-1] != args.through:
        parser.error("滚动截止日必须是交易日")
    with args.csv.open(encoding="utf-8-sig", newline="") as source:
        rows = read_rolling(source)
    reports = []
    db = sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        db.execute("BEGIN")
        for symbol in learning_data.SYMBOLS:
            records = db.execute(
                "SELECT value FROM records WHERE area=? AND key BETWEEN ? AND ? ORDER BY key",
                ("learning_minutes/" + symbol, dates[0], dates[-1]),
            )
            history = [json.loads(r[0]) for r in records]
            if not rows[symbol] or [d["day"] for d in history] != dates:
                raise ValueError(f"{symbol} 缺少滚动记录或分钟缓存")
            reports.append(summarize(symbol, history, rows[symbol], regime.DEFAULT))
    finally:
        db.close()
    write_summary(reports, sys.stdout)


if __name__ == "__main__":
    main()
