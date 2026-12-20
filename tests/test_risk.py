"""Isolated synthetic tests for policy selection, risk limits and execution."""

from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from quant import regime, resonance, risk

KEY = "trend-2-15-1-15/flow"
DAY = "2026-12-18"


def unit(day=DAY, price=3996.0, side="long"):
    f = {
        "time": day + " 10:30:00",
        "ranges": [2.0] * 14,
        "atr": 2.0,
        "efficiency": 0.2,
        "volumeRatio": 1.0,
        "volatility": 1.0,
    }
    p = resonance.position(f, side, risk.RULES[KEY][0], 4000, "test")
    risk.prepare(p, KEY, f, regime.DEFAULT, 300)
    return risk.unit_trade(p, price, day + " 10:32:00", "exit", regime.DEFAULT)


def test_calendar_is_three_years_and_holdout_never_selects():
    days = risk.dates(DAY)
    assert len(days) == 727 and days[0] == "2023-12-19"
    assert days[-2:] == ["2026-12-17", DAY]
    with pytest.raises(ValueError, match="自然年"):
        risk.walk([], days, regime.DEFAULT, "IM0")
    with pytest.raises(ValueError, match="紧邻"):
        risk.validate({"end": days[-2]}, [], days[-2:])
    with pytest.raises(ValueError, match="连续完整"):
        risk.tapes([], days, regime.DEFAULT, 200, {})


@pytest.mark.parametrize("side", ["long", "short"])
def test_integer_risk_budget_independent_of_result(side):
    x = unit(side=side)
    account = risk.book()
    assert risk.size(account, x) == risk.size(account, unit(side=side, price=4200)) == 4
    assert risk.size(account, dict(x, riskPerLot=5400)) == 2
    assert risk.size(account, dict(x, riskPerLot=12501)) == 0
    assert risk.size(account, dict(x, notional=2_600_000)) == 1
    assert risk.size(dict(account, equity=4_950_000), x) == 2
    assert risk.size(dict(account, equity=4_900_500), x) == 0


def test_losing_streak_crosses_weekend_then_counts_real_losses():
    b = risk.book()
    x = unit()
    rows = []
    for lots in (4, 4, 2):
        assert risk.size(b, x) == lots
        rows.append(risk.post(b, x, lots))
    assert rows[-1]["breaker"] and b["blockedUntil"] == "2026-12-21"
    assert not risk.size(b, x) and not risk.size(b, unit("2026-12-21"))
    assert risk.size(b, unit("2026-12-22")) == 4
    rows.append(risk.post(b, unit("2026-12-22"), 4))
    assert b["streak"] == 1 and risk.metrics(rows)["maxLossStreak"] == 4
    assert not risk.post(b, unit(price=4010), 4)["lossStreak"]


def test_one_gap_locks_all_following_entries_even_after_refit():
    b = risk.book()
    x = unit(price=3700)
    r = risk.post(b, x, 4)
    assert r["halted"] and r["ddPct"] > 2
    assert not risk.size(b, unit("2027-03-08"))


def test_drawdown_uses_adverse_price_and_does_not_confuse_net_with_gross():
    b = risk.book()
    x = unit(price=4001)
    assert x["net"] < 0 < x["gross"]
    row = risk.post(b, dict(x, worst=-7.0), 3)
    assert row["lossStreak"] == 1
    assert row["net"] == pytest.approx(row["gross"] - row["slippage"] - row["fees"])
    assert row["stress"] < row["net"]
    assert risk.metrics([row])["drawdown"] == 6300


def test_entry_path_independent_of_low_after_signal_but_includes_expiry_bar():
    at = datetime.fromisoformat(DAY + " 09:30:00")
    bars = [
        {
            "time": (at + timedelta(minutes=i)).isoformat(" "),
            "open": 4000,
            "close": 4000,
            "low": 3999,
            "high": 4001,
            "volume": 1,
        }
        for i in range(1, 76)
    ]
    f = risk.features(bars[:60])
    bars[-1]["low"] = 3997
    row = risk._path(bars, 60, f, "long", KEY, "test", regime.DEFAULT, 200)
    assert row["exitReason"] == "到期平仓" and row["adverse"] == 3997
    assert row["worst"] < row["net"] < 0
    bars[60].update(low=3980, high=4020)
    row = risk._path(bars, 60, f, "long", KEY, "test", regime.DEFAULT, 200)
    assert row["adverse"] == row["initialStop"] == row["exit"]


def test_filter_liquidity_shock_and_opposing_regime_requirements():
    f = {"volumeRatio": 1, "volatility": 1, "efficiency": 0.3}
    assert risk.allowed(f, KEY)
    assert not risk.allowed(dict(f, volumeRatio=0.49), KEY)
    assert not risk.allowed(dict(f, volatility=1.81), KEY)
    assert not risk.allowed(dict(f, efficiency=0.05), KEY.replace("flow", "er"))
    assert not risk.allowed(f, "fade-2-15-1-15/er")


def test_overlap_and_daily_cooldown_do_not_use_later_outcomes():
    a = unit()
    b = dict(a, time=DAY + " 10:31:00", net=100)
    c = dict(a, time=DAY + " 10:32:00", exitTime=DAY + " 10:34:00")
    rows, _ = risk.replay(
        [dict(x, filtered=False) for x in (a, b, c)], [DAY], risk.book()
    )
    assert [r["time"] for r in rows] == [a["time"], c["time"]]


@pytest.mark.parametrize(
    "field",
    ["thin", "overfit", "few_wins", "sparse", "dd", "unprofitable", "cost", "loss_day"],
)
def test_history_gate_combines_all_requirements(field):
    m = {
        "stress": 5000,
        "samples": 180,
        "halted": False,
        "ddPct": 0.1,
        "net": 6000,
        "drawdown": 5000,
        "exBest3": 300,
    }
    p = {
        "stressPositive": 6,
        "folds": [{"stats": m.copy()} for _ in range(8)],
        "train": m.copy(),
        "roll": m.copy(),
    }
    days = [m.copy(), m.copy()]
    test = deepcopy(m)
    assert not risk.failures(p, test, days)
    if field == "thin":
        test["samples"] = 5
    if field == "overfit":
        p["roll"]["exBest3"] = -1
    if field == "few_wins":
        p["stressPositive"] = 5
    if field == "sparse":
        p["folds"][0]["stats"]["samples"] = 9
    if field == "dd":
        p["roll"]["ddPct"] = 2
    if field == "unprofitable":
        p["train"]["net"] = 4000
    if field == "cost":
        test["stress"] = 0
    if field == "loss_day":
        days[1]["stress"] = -500
    assert risk.failures(p, test, days)
