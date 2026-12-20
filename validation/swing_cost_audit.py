"""Offline cost attribution for the archived risk-2 rolling books.

Run from the repository root with python -m validation.swing_cost_audit.
The output is CSV on stdout. No database, service or network is used.
"""

import csv
import json
import sys
from collections import defaultdict
from math import isclose
from pathlib import Path

from quant import swing_cost

BASE = Path(__file__).resolve().parent
DATE = "2026-12-18"
MONEY = {
    "gross": "毛利元",
    "fees": "手续费元",
    "slippage": "滑点元",
    "net": "净利元",
    "stress": "压力净利元",
}
SIDES = {"多": "long", "空": "short"}
FIELDS = {
    "samples": "笔数",
    "lots": "总手数",
    **MONEY,
    "cost": "总成本元",
    "grossPts": "每手毛点",
    "feePts": "每手手续费点",
    "slippagePts": "每手滑点",
    "costPts": "每手成本点",
    "netPts": "每手净点",
    "needPts": "保本需补点",
    "feeCap": "手续费上限元",
    "feeRatio": "手续费上限比",
    "slipCapTicks": "单边滑点上限跳",
    "coverage": "成本覆盖率",
    "zeroSlipNet": "零滑点净元",
    "zeroFeeNet": "零手续费净元",
    "feeZeroSlip": "零滑点手续费元",
    "slipStep": "单边增加一跳成本元",
}


def compare(left, right, keys, label, tolerance=1e-6):
    for key in keys:
        if not isclose(left[key], right[key], rel_tol=0, abs_tol=tolerance):
            raise ValueError(
                f"{label} {key} 无法复现，{left[key]} 与 {right[key]} 不符"
            )


def load(name):
    with (BASE / f"{name}-{DATE}.csv").open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def reports():
    archive = json.loads((BASE / f"risk-{DATE}.json").read_text(encoding="utf-8"))
    by_trade = defaultdict(list)
    one_lot = defaultdict(list)
    for row in load("risk"):
        if row["区间"] != "滚动":
            continue
        symbol, side = row["品种"], SIDES[row["方向"]]
        old = archive[symbol]
        if old["version"] != "risk-2" or int(row["每点元"]) != old["multiplier"]:
            raise ValueError("模型版本或乘数不一致")
        if row["信号时间"][:10] != row["退出时间"][:10]:
            raise ValueError("旧版应全部日内平仓")
        args = (
            side,
            float(row["模拟入场"]),
            float(row["模拟退出"]),
            False,
            {**old["fees"], "overnight": old["fees"]["open"]},
            old["multiplier"],
        )
        trade = swing_cost.fill(*args, int(row["手数"]))
        check = {k: float(row[label]) for k, label in MONEY.items()}
        check.update(
            stressFees=float(row["压力手续费元"]),
            stressSlippage=float(row["压力滑点元"]),
        )
        compare(trade, check, check, row["信号时间"])
        by_trade[symbol, side].append(trade)
        one_lot[symbol, side].append(swing_cost.fill(*args))
    controls = defaultdict(list)
    for row in load("risk-controls"):
        if row["group"] in ("固定一手", "无过滤一手"):
            controls[row["symbol"], row["side"], row["group"]].append(row)
    for symbol, old in archive.items():
        for label, side in SIDES.items():
            args = side, old["fees"], old["multiplier"]
            direct = swing_cost.analysis(by_trade[symbol, side])
            prior = swing_cost.prior(old[side]["roll"], *args)
            compare(direct, prior, FIELDS, f"{symbol} {side} 逐笔与汇总")
            yield symbol, label, "原仓位", direct
            yield (
                symbol,
                label,
                "原成交改一手",
                swing_cost.analysis(one_lot[symbol, side]),
            )
            for key, control in [("oneLot", "固定一手"), ("unfiltered", "无过滤一手")]:
                folds = controls[symbol, side, control]
                if sorted(int(r["fold"]) for r in folds) != list(range(1, 9)):
                    raise ValueError("固定一手验证窗口缺失或重复")
                total = {
                    k: sum(float(r[k]) for r in folds) for k in ("samples", *MONEY)
                }
                value = swing_cost.prior(old[side][key], *args)
                # Each window in the controls file is rounded to four decimals.
                compare(total, value, total, f"{symbol} {side} {control}", 0.000401)
                if value["samples"] != value["lots"]:
                    raise ValueError("固定一手对照手数不一致")
                yield symbol, label, control, value


def main():
    records = list(reports())
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["主连", "方向", "口径", *FIELDS.values()])
    for symbol, side, group, values in records:
        writer.writerow([symbol, side, group, *(values[k] for k in FIELDS)])


if __name__ == "__main__":
    main()
