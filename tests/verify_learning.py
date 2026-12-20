"""Reproduce current trials from SQLite, without a new fit on the holdout.

Run .venv/bin/python -m tests.verify_learning --csv /tmp/calls.csv
Omit --csv to check the trial summaries without writing any files.
"""

import argparse
import csv
from datetime import datetime
from pathlib import Path

from quant import learning_data as data
from quant import sentinel_learning as learn
from quant import signal_fit as fit
from quant import store, twoday


def replay(symbol):
    report = store.get("sentinel_review", symbol)
    assert not report["error"], report["error"]
    latest = report["latest"]
    status = learn.summary(symbol, latest["cost"])
    assert status["current"]
    trial = status["latest"]
    dates = twoday.sessions("CFFEX", latest["through"], data.LENGTH)
    days = [store.get("learning_minutes/" + symbol, d) for d in dates[:-2]]
    assert learn._digest(days) == trial["history_hash"]
    trained = days[: data.TRAIN]
    cost = trial["cost"]
    assert learn._digest([fit.VERSION, symbol, cost, trained]) == trial["train_id"]
    frozen = store.get("learning_frozen", trial["train_id"])
    reproduced = fit.select(
        [b for d in trained for b in d["bars"]], dates[: data.TRAIN], cost
    )
    assert all(frozen[k] == v for k, v in reproduced.items())
    pair = store.get("learning_input", symbol)
    assert pair["id"] == trial["report_id"] == latest["id"]
    assert pair["digest"] == learn._digest(pair["bars"]) == trial["pair_hash"]
    data.verify_pair(latest, pair["bars"], datetime.now(learn.ZONE))
    check = [b for d in days[data.TRAIN :] for b in d["bars"]]
    result = fit.validate(frozen, check, pair["bars"], dates, cost)
    assert all(trial[k] == v for k, v in result.items())
    print(
        symbol,
        trial["through"],
        trial["label"],
        "原始",
        trial["test"]["before"]["net"],
        "候选",
        trial["test"]["after"]["net"],
        "通过",
        trial["accepted"],
    )
    for row in fit.outcomes(pair["bars"], cost):
        signal = row["signal"]
        gross, net = row["gross"], row["net"]
        reason = (
            "反向"
            if gross < 0
            else "持平"
            if gross == 0
            else "成本抵消"
            if net <= 0
            else "净胜"
        )
        yield [
            symbol,
            trial["contracts"][row["time"][:10]],
            row["time"],
            "偏多" if row["side"] == "long" else "偏空",
            signal["score"],
            *(f["points"] for f in signal["factors"]),
            row["entry"],
            row["exit"],
            gross,
            cost,
            net,
            reason,
            trial["label"],
            "保留" if fit.matches(trial["rule"], signal) else "过滤",
        ]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--csv", type=Path)
    args = cli.parse_args()
    rows = [row for symbol in data.SYMBOLS for row in replay(symbol)]
    print("已复现信号", len(rows))
    if args.csv:
        with args.csv.open("x", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [
                    "主连",
                    "合约",
                    "信号时间（北京）",
                    "方向",
                    "总分",
                    "均线分",
                    "分段均价分",
                    "突破分",
                    "量比分",
                    "持仓分",
                    "次分钟开盘",
                    "第五分钟收盘",
                    "毛点数",
                    "往返成本",
                    "净点数",
                    "归类",
                    "候选规则",
                    "候选判定",
                ]
            )
            writer.writerows(rows)


if __name__ == "__main__":
    main()
