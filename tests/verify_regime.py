"""Read-only audit of current regime trials. Optionally export a new CSV."""

import argparse
import csv
from collections import Counter
from datetime import datetime
from pathlib import Path

from quant import learning_data, regime, store, twoday
from quant import regime_service as svc

HEADER = [
    "主连",
    "月份合约",
    "区间",
    "阶段",
    "信号时间（北京时间）",
    "方向",
    "策略",
    "原信号",
    "方向关系",
    "参数",
    "次分钟开盘",
    "第五分钟收盘",
    "毛点数",
    "手续费点",
    "滑点",
    "净点数",
    "压力净点数",
]


def reconstruct(symbol):
    ref = store.get("sentinel_review", symbol)
    assert not ref["error"]
    report = ref["latest"]
    state = store.get("regime_state", symbol)
    assert not state["error"]
    trial = store.get(svc._area(symbol), state["id"])
    assert trial["id"] == svc._target(report, svc.pricing())
    dates = twoday.sessions("CFFEX", trial["through"], regime.LENGTH)
    history = [store.get("learning_minutes/" + symbol, d) for d in dates[:-2]]
    assert (
        svc._digest([symbol, regime.VERSION, trial["fees"], history])
        == trial["trainId"]
    )
    frozen = store.get("regime_frozen", trial["trainId"])
    bars = [b for day in history for b in day["bars"]]
    walk = regime.walk(bars, dates[:-2], trial["fees"])
    assert all(frozen[k] == v for k, v in walk.items())
    pair = store.get("learning_input", symbol)
    assert pair["digest"] == svc._digest(pair["bars"]) == trial["pairHash"]
    assert pair["id"] == trial["report_id"] == report["id"]
    learning_data.verify_pair(report, pair["bars"], datetime.now(svc.ZONE))
    fresh = regime.validate(frozen, pair["bars"], dates[-2:])
    for side in regime.SIDES:
        assert all(trial[side][k] == v for k, v in fresh[side].items())
    observations = regime.observations(bars + pair["bars"], dates)
    labels = {"long": "多", "short": "空", "flat": "无"}
    for side in regime.SIDES:
        model = trial[side]
        sections = [
            *model["folds"],
            {
                "start": dates[-2],
                "end": dates[-1],
                "rule": model["rule"],
                "stats": model["test"],
            },
        ]
        for i, section in enumerate(sections):
            subset = [
                r
                for r in observations
                if section["start"] <= r[0][:10] <= section["end"]
            ]
            original = {r[0]: r[2] for r in subset}
            key = section["rule"]
            _, data = regime._tapes(subset, side, trial["fees"], [key])
            assert regime.metrics(data[key]) == section["stats"]
            for trade in data[key]:
                at = trade["time"]
                old = original[at]
                action = "新增" if old == "flat" else "同向" if old == side else "反向"
                yield [
                    symbol,
                    trial["contracts"][at[:10]],
                    "留出" if i == regime.FOLDS else "滚动",
                    i + 1,
                    at,
                    labels[side],
                    trade["kind"],
                    labels[old],
                    action,
                    key,
                    *(
                        trade[k]
                        for k in (
                            "entry",
                            "exit",
                            "gross",
                            "fees",
                            "slippage",
                            "net",
                            "stress",
                        )
                    ),
                ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path)
    args = parser.parse_args()
    rows = [r for s in learning_data.SYMBOLS for r in reconstruct(s)]
    assert len(rows) == len({(r[0], r[4]) for r in rows})
    for period in ("滚动", "留出"):
        subset = [r for r in rows if r[2] == period]
        print(
            period,
            len(subset),
            dict(Counter(r[8] for r in subset)),
            dict(Counter(r[6] for r in subset)),
        )
    if args.csv:
        with args.csv.open("x", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(HEADER)
            writer.writerows(sorted(rows, key=lambda r: (r[4], r[0])))


if __name__ == "__main__":
    main()
