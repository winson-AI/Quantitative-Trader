"""Synthetic rolling entries only. No service, cache or network access."""

import csv
from datetime import datetime, timedelta
from io import StringIO

import pytest

from quant import horizon_audit as audit
from quant import regime, twoday

DATES = twoday.sessions("CFFEX", "2026-12-16", 60)
FEES = {"open": 0.23, "close": 2.3, "tick": 0.2, "slip": 2}


@pytest.fixture(scope="module")
def history():
    days = []
    for d in DATES:
        bars = []
        for start, sign in (("09:30", 1), ("13:00", -1)):
            opening = datetime.fromisoformat(f"{d} {start}")
            for minute in range(1, 121):
                close = 4000 + sign * minute
                bars.append(
                    {
                        "time": (opening + timedelta(minutes=minute)).isoformat(" "),
                        "open": close - sign,
                        "high": close + 1,
                        "low": close - 1,
                        "close": close,
                        "volume": 5,
                        "oi": 1000,
                    }
                )
        days.append({"day": d, "contract": "IF2612", "bars": bars})
    return days


def entry(day, i=19, side="long"):
    b = day["bars"]
    return regime.trade(
        side, b[i + 1]["open"], b[i + 5]["close"], b[i]["time"], "趋势回调", FEES
    )


def test_intersection_preserves_entry_and_never_crosses_break_or_close(history):
    # 10:30 and 14:00 signals can exit exactly at 11:30 and 15:00.
    # Five minutes later they remain in the original population only.
    rows = [
        entry(history[0], 59),
        entry(history[0], 64),
        entry(history[-1], 179, "short"),
        entry(history[-1], 184, "short"),
    ]
    summary = audit.summarize("IF0", history, rows, FEES)
    for side, sign, fold in [("long", 1, 0), ("short", -1, 4)]:
        s = summary[side]
        assert s["full"]["samples"] == 2
        assert s["folds"][fold]["full"] == s["full"]
        assert s["folds"][fold]["common"] == s["common"]
        assert s["folds"][1]["full"]["samples"] == 0
        for h in (5, 15, 30, 60):
            stats = s["common"][str(h)]
            assert stats["samples"] == 1 and stats["gross"] == h
            assert stats["slippage"] == 0.8
            open_price = 4000 + sign * 60
            close_price = open_price + sign * h
            fee = (
                (open_price + sign * 0.4) * 0.23 + (close_price - sign * 0.4) * 2.3
            ) / 10000
            assert stats["fees"] == round(fee, 8)
            assert stats["net"] == round(h - fee - 0.8, 8)
            assert stats["stress"] < stats["net"]
            assert "drawdown" not in stats


def test_overlap_is_not_deduplicated_and_all_exits_must_have_prints(history):
    rows = [entry(history[11], i) for i in [19, 24]]
    full = audit.summarize("IF0", history, rows, FEES)["long"]
    assert full["common"]["60"]["samples"] == 2
    assert full["common"]["60"]["gross"] == 120
    # Only the first event's 30-minute exit is untraded.
    changed = history.copy()
    b = history[11]["bars"].copy()
    b[49] = dict(b[49], volume=0)
    changed[11] = dict(history[11], bars=b)
    reduced = audit.summarize("IF0", changed, rows, FEES)["long"]
    assert full["full"] == reduced["full"]
    assert all(v["samples"] == 1 for v in reduced["common"].values())


def test_ledger_rejects_duplicate_wrong_contract_fold_price_or_cost(history):
    row = entry(history[12]) | {"fold": 2, "contract": "IF2612"}
    for change in [
        {"fold": 1},
        {"contract": "IF2703"},
        {"time": DATES[12] + " 09:51:00"},
        {"time": "2026-12-17 09:50:00"},
        {"entry": 4020.2},
        {"exit": 4026},
        {"net": 5},
        {"fees": 0},
        {"slippage": 0.4},
        {"stress": 0},
    ]:
        with pytest.raises(ValueError):
            audit.summarize("IF0", history, [row | change], FEES)
    with pytest.raises(ValueError):
        audit.summarize("IF0", history, [row, row], FEES)
    with pytest.raises(ValueError):
        audit.summarize("IF0", history, [row], regime.DEFAULT)


def test_no_padding_or_partial_history(history):
    for changed in [
        history[1:],
        [history[1], *history[1:]],
        [dict(history[0], contract="IH2612"), *history[1:]],
        [dict(history[0], bars=history[0]["bars"][1:]), *history[1:]],
    ]:
        with pytest.raises(ValueError):
            audit.summarize("IF0", changed, [], FEES)


def test_frozen_folds_are_replayed_without_tuning_or_using_holdout(
    monkeypatch, history
):
    rows = [entry(history[i]) for i in range(0, 60, 12)]

    def observations(bars, dates):
        assert dates == DATES and len(bars) == 60 * 240
        f = {
            "eff": 1,
            "delta": 3,
            "sign": 1,
            "dip": 1,
            "wick": 0,
            "turn": 0.5,
            "distance": 1,
        }
        return [(r["time"], f, "flat", r["entry"], r["exit"]) for r in rows]

    monkeypatch.setattr(regime, "observations", observations)
    monkeypatch.setattr(regime, "_select", lambda *a: pytest.fail("unexpected tuning"))
    frozen = {"end": DATES[-1], "fees": FEES}
    for side in ("long", "short"):
        frozen[side] = {
            "folds": [
                {
                    "start": DATES[i * 12],
                    "end": DATES[i * 12 + 11],
                    "rule": "25-4-8-1",
                    "stats": regime.metrics([row] if side == "long" else []),
                }
                for i, row in enumerate(rows)
            ]
        }
    expected = audit.summarize("IF0", history, rows, FEES)
    assert audit.from_trial("IF0", history, frozen) == expected
    frozen["long"]["folds"][-1]["stats"]["net"] += 1
    with pytest.raises(ValueError, match="无法复现"):
        audit.from_trial("IF0", history, frozen)


def test_csv_excludes_holdout_and_reconciles_summary(history):
    stream = StringIO()
    writer = csv.writer(stream)
    writer.writerow(
        [
            "主连",
            "月份合约",
            "区间",
            "阶段",
            "信号时间（北京时间）",
            "方向",
            "策略",
            "次分钟开盘",
            "第五分钟收盘",
            "毛点数",
            "手续费点",
            "滑点",
            "净点数",
            "压力净点数",
        ]
    )
    row = entry(history[0])
    writer.writerow(
        [
            "IF0",
            "IF2612",
            "滚动",
            1,
            row["time"],
            "多",
            row["kind"],
            *(row[k] for k in audit.FIELDS),
        ]
    )
    writer.writerow(["IF0", "IF2703", "留出", 6])
    stream.seek(0)
    rows = audit.read_rolling(stream)
    assert rows["IF0"] == [row | {"fold": 1, "contract": "IF2612"}]
    summary = audit.summarize("IF0", history, rows["IF0"], FEES)
    output = StringIO()
    audit.write_summary([summary], output)
    output.seek(0)
    records = list(csv.DictReader(output))
    assert len(records) == 60
    assert records[0]["窗口"] == "合计" and records[0]["样本"] == "全量"
    assert float(records[0]["净点"]) == row["net"]
