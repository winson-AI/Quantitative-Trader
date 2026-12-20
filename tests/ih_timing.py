"""Explain the frozen choice using only the final development fit. No model writes."""

import csv
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from quant import ih_night as ih
from quant import store
from quant.regime_service import ZONE
from tests.verify_ih import check, load, read


def run(db):
    state = read(db, "ih_state", "IH0")
    trial = read(db, "ih_trials/IH0", state["id"])
    frozen = read(db, "ih_frozen", trial["trainId"])
    n = frozen["trainDays"]
    dates = ih.dates(trial["through"])[: -(2 + ih.INDEPENDENT)]
    check(dates[-1] == frozen["end"], "development cutoff")
    # Only already-known sessions can influence gap budgets.
    development = load(db, dates[-n - 90 :], datetime.now(ZONE))
    paths = ih.tapes(
        development[-n:],
        frozen["fees"],
        {s: ih.RULES for s in ih.SIDES},
        prefix=development[:-n],
    )
    out = []
    for side, options in paths.items():
        winner, scores = ih.select(options, dates[-n:])
        check(
            winner == frozen[side]["rule"] and scores == frozen[side]["scores"],
            "frozen ranking",
        )
        for key, (_, _, length, level) in ih.RULES.items():
            pair = ih.pair(options[key])
            if key == winner:
                check(pair == frozen[side]["train"], "frozen sizing")
            for size, m in pair.items():
                out.append(
                    [
                        "多" if side == "long" else "空",
                        dates[-n],
                        dates[-1],
                        key,
                        ih.describe(key),
                        length,
                        level,
                        int(key == winner),
                        scores.get(key, ""),
                        "固定" if size == "fixed" else "动态",
                        *[
                            m[k]
                            for k in (
                                "samples",
                                "lots",
                                "gaps",
                                "gross",
                                "fees",
                                "slippage",
                                "net",
                                "stress",
                                "exBest3",
                                "stressDrawdown",
                                "trimDrawdown",
                                "trimDdPct",
                                "gapWorst",
                                "gapTail",
                            )
                        ],
                    ]
                )
    return trial["through"], out


if __name__ == "__main__":
    with closing(
        sqlite3.connect(store.DB.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        day, rows = run(db)
    path = Path(__file__).resolve().parents[1] / "validation" / f"ih-timing-{day}.csv"
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(
            [
                "方向",
                "训练起",
                "训练止",
                "编号",
                "规则",
                "回看分钟",
                "阈值",
                "入选规则",
                "固定手数选参得分",
                "仓位",
                "笔数",
                "手数",
                "平昨笔数",
                "毛利",
                "手续费",
                "滑点",
                "净利",
                "压力净利",
                "去三日压力净利",
                "压力回撤",
                "去三日压力回撤",
                "去三日压力回撤百分比",
                "最差跳空",
                "尾部均值",
            ]
        )
        writer.writerows(rows)
    print(path, len(rows))
