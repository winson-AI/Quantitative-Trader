"""Reproduce multi-horizon trials offline, including matched time-only exits."""

import argparse
import csv
from collections import Counter
from datetime import datetime
from pathlib import Path

from quant import learning_data, regime, resonance, store, twoday
from quant import regime_service as svc

HEADER = [
    "品种",
    "月份合约",
    "方向",
    "区间",
    "窗口",
    "参数",
    "信号时间",
    "退出时间",
    "最长持有到",
    "策略",
    "模拟入场",
    "模拟退出",
    "初始止损",
    "初始目标",
    "退出时止损",
    "退出时目标",
    "退出原因",
    "毛点",
    "手续费",
    "滑点",
    "净点",
    "压力净点",
    "同入场仅到期退出净点",
    "持有分钟",
]


def reconstruct(symbol):
    version = store.get("multi_state", symbol)
    reference = store.get("sentinel_review", symbol)
    assert not version["error"] and not reference["error"]
    trial = store.get("multi_trials/" + symbol, version["id"])
    report = reference["latest"]
    assert trial["id"] == svc._target(report, svc.pricing(), resonance)
    dates = twoday.sessions("CFFEX", trial["through"], resonance.LENGTH)
    history = [store.get("learning_minutes/" + symbol, day) for day in dates[:-2]]
    fees = trial["fees"]
    assert svc._digest([symbol, resonance.VERSION, fees, history]) == trial["trainId"]
    frozen = store.get("multi_frozen", trial["trainId"])
    bars = [b for day in history for b in day["bars"]]
    walk = resonance.walk(bars, dates[:-2], fees)
    assert all(frozen[k] == v for k, v in walk.items())
    pair = store.get("learning_input", symbol)
    assert pair["id"] == trial["report_id"] == report["id"]
    assert pair["digest"] == svc._digest(pair["bars"]) == trial["pairHash"]
    learning_data.verify_pair(report, pair["bars"], datetime.now(svc.ZONE))
    fresh = resonance.validate(frozen, pair["bars"], dates[-2:])
    closes = {bar["time"]: bar for bar in bars + pair["bars"]}
    keys = {s: {r["rule"] for r in trial[s]["folds"]} for s in regime.SIDES}
    tapes, _ = resonance.tapes(bars, dates[:-2], fees, keys)
    for side in regime.SIDES:
        result = trial[side]
        assert all(result[k] == v for k, v in fresh[side].items())
        previous = ""
        all_rows = []
        sections = []
        for i, fold in enumerate(result["folds"], 1):
            subset = regime._slice(
                tapes[side][fold["rule"]], [fold["start"], fold["end"]]
            )
            assert regime.metrics(subset) == fold["stats"]
            all_rows.extend(subset)
            sections.append(("滚动", i, subset))
        assert regime.metrics(all_rows) == result["roll"]
        sections.append(("留出", 0, result["trades"]))
        for phase, i, subset in sections:
            for r in subset:
                assert previous <= r["time"] < r["exitTime"] <= r["due"]
                previous = r["exitTime"]
                mark = closes[r["due"]]
                assert mark["volume"]
                fixed = regime.trade(
                    side, r["entry"], mark["close"], r["time"], r["kind"], fees
                )
                minutes = int(
                    (
                        datetime.fromisoformat(previous)
                        - datetime.fromisoformat(r["time"])
                    ).total_seconds()
                    / 60
                )
                yield [
                    symbol,
                    trial["contracts"][r["time"][:10]],
                    "多" if side == "long" else "空",
                    phase,
                    i,
                    *(
                        r[k]
                        for k in (
                            "rule",
                            "time",
                            "exitTime",
                            "due",
                            "kind",
                            "entry",
                            "exit",
                            "initialStop",
                            "initialTarget",
                            "stop",
                            "target",
                            "exitReason",
                            "gross",
                            "fees",
                            "slippage",
                            "net",
                            "stress",
                        )
                    ),
                    fixed["net"],
                    minutes,
                ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path)
    args = parser.parse_args()
    rows = [r for s in learning_data.SYMBOLS for r in reconstruct(s)]
    for phase in ("滚动", "留出"):
        these = [r for r in rows if r[3] == phase]
        print(phase, len(these), dict(Counter(r[16] for r in these)))
        for s in learning_data.SYMBOLS:
            for direction in ("多", "空"):
                values = [r for r in these if r[0] == s and r[2] == direction]
                print(
                    s,
                    direction,
                    len(values),
                    "动态 / 沿用入场但仅到期退出",
                    round(sum(r[20] for r in values), 2),
                    round(sum(r[22] for r in values), 2),
                )
    if args.csv:
        with args.csv.open("x", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(HEADER)
            writer.writerows(sorted(rows, key=lambda r: (r[6], r[0])))


if __name__ == "__main__":
    main()
