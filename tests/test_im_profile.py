"""Offline diagnosis with synthetic, known price and equity paths."""

import csv
from datetime import datetime, timedelta
from io import StringIO

import pytest

from quant import im_profile as audit
from quant import regime, resonance, twoday


def ledger(values):
    return [
        {
            "time": f"2026-11-02 10:{5 * i:02d}:00",
            "exitTime": f"2026-11-02 10:{5 * i + 4:02d}:00",
            "net": v,
            "session": "上午",
            "kind": "共振回调",
            "rule": "trend-2-15-2-60",
            "fold": 1,
            "exitReason": "到期平仓",
            **dict.fromkeys(audit.FEATURES, 1),
        }
        for i, v in enumerate(values)
    ]


def test_equity_tied_loss_streaks_peak_valley_and_first_recovery():
    rows = ledger([10, -3, -4, 2, 5, -1, -2, 7])
    curve, risk = audit.equity(rows)
    assert [r["equity"] for r in curve] == [10, 7, 3, 5, 10, 9, 7, 14]
    assert [r["drawdown"] for r in curve] == [0, 3, 7, 5, 0, 1, 3, 0]
    assert (risk["depth"], risk["peak"], risk["bottom"], risk["recovery"]) == (
        7,
        1,
        3,
        5,
    )
    assert risk["longest"] == [
        {"first": 2, "last": 3, "count": 2, "net": -7},
        {"first": 6, "last": 7, "count": 2, "net": -3},
    ]
    assert "equity" not in rows[0]


def test_initial_capital_is_zero_and_partial_recovery_is_not_full():
    _, risk = audit.equity(ledger([-4, -2, 5]))
    assert risk["peak"] == 0 and risk["bottom"] == 2 and risk["depth"] == 6
    assert risk["recovery"] is None
    overlap = ledger([1, 2])
    overlap[1]["time"] = overlap[0]["time"]
    with pytest.raises(ValueError, match="重叠"):
        audit.equity(overlap)


def test_nonwinners_include_breakeven_and_concentration_uses_only_positive_profits():
    rows = ledger([8, -1, 0, -2, 2])
    rows[1]["volumeRatio"] = None
    rows[2]["volumeRatio"] = 3
    result = audit.profile(rows)
    assert result["positive"]["n"] == 2 and result["nonpositive"]["n"] == 3
    assert result["nonpositive"]["losses"] == 2
    assert result["nonpositive"]["features"]["volumeRatio"] == [1.5, 2, 2.5]
    assert result["concentration"][1] == {"amount": 8, "share": 0.8, "remaining": -1}
    assert result["winningDays"] == 1 and result["withoutTopDays"] == 0
    assert audit.profile(ledger([-1]))["concentration"][1]["share"] is None


def bars(day, afternoon=False):
    origin = datetime.fromisoformat(day + (" 13:00" if afternoon else " 09:30"))
    return [
        {
            "time": (origin + timedelta(minutes=i)).isoformat(" "),
            "open": 4000 + i - 1,
            "close": 4000 + i,
            "low": 4000 + i - 1,
            "high": 4000 + i + 1,
            "volume": 20 if 56 <= i <= 60 else 10,
            "oi": 1000 + i,
        }
        for i in range(1, 121)
    ]


def test_signal_features_have_fixed_lookbacks_and_no_lunch_splice():
    morning = bars("2026-11-02")
    f = audit.entry_features(morning[:60])
    assert f["er15"] == f["er60"] == 1
    assert f["atr"] == 2 and f["turn"] == 0.5
    assert f["oiChange"] == 5 and f["volumeRatio"] == 2
    morning[59]["close"] = 4058
    morning[59]["low"] = 4058
    changed = audit.entry_features(morning[:60])
    assert changed["er15"] == pytest.approx(13 / 15)
    assert changed["er60"] == pytest.approx(58 / 60)
    for b in morning[40:55]:
        b["volume"] = 0
    assert audit.entry_features(morning[:60])["volumeRatio"] is None
    with pytest.raises(ValueError):
        audit.entry_features(morning[-30:] + bars("2026-11-02", True)[:30])


def test_csv_filters_symbol_side_and_rolling_before_reading_values():
    stream = StringIO()
    writer = csv.writer(stream)
    writer.writerow(
        ["品种", "方向", "区间", "窗口", "持有分钟", *audit.TEXT, *audit.NUMERIC]
    )
    for tags in [("IF0", "多", "滚动"), ("IM0", "空", "滚动"), ("IM0", "多", "留出")]:
        writer.writerow(tags)
    writer.writerow(
        [
            "IM0",
            "多",
            "滚动",
            1,
            5,
            *(["test"] * len(audit.TEXT)),
            *([-1] * len(audit.NUMERIC)),
        ]
    )
    stream.seek(0)
    result = audit.read_entries(stream)
    assert len(result) == 1 and result[0]["net"] == -1


@pytest.fixture(scope="module")
def synthetic():
    dates = twoday.sessions("CFFEX", "2026-12-16", 120)
    key = "trend-2-15-2-60"
    history = []
    for i, day in enumerate(dates):
        am = bars(day)
        # A pullback and turn at minute 60, only once per 20-session fold.
        if i % 20 == 0:
            am[58].update(low=4054, close=4054)
            am[59].update(open=4054, low=4054, close=4055, high=4056)
            for r in am[60:]:
                r.update(open=4055, low=4054, high=4056, close=4055)
            close = 4058 if i % 40 == 0 else 4052
            am[-1].update(close=close, high=max(4056, close), low=min(4054, close))
        history.append({"day": day, "contract": "IM2612", "bars": am + bars(day, True)})
    all_bars = [b for d in history for b in d["bars"]]
    tapes, _ = resonance.tapes(
        all_bars, dates, regime.DEFAULT, {"long": [key], "short": []}
    )
    trades = tapes["long"][key]
    assert len(trades) == 6 and all(r["exitTime"] == r["due"] for r in trades)
    rows = [
        dict(r, fold=i, contract="IM2612", fixed=r["net"], minutes=60)
        for i, r in enumerate(trades, 1)
    ]
    return history, rows


def test_cache_replay_keeps_both_outcomes_and_never_refits(synthetic, monkeypatch):
    history, rows = synthetic
    monkeypatch.setattr(
        regime, "_select", lambda *args: pytest.fail("unexpected re-selection")
    )
    result = audit.reproduce(history, rows)
    assert len(result) == 6 and sum(r["net"] > 0 for r in result) == 3
    # The same prefix leads to different future exits. Pre-entry features match.
    for k in audit.FEATURES:
        assert result[0][k] == result[1][k]
    output = StringIO()
    audit.write_curve(result, output)
    output.seek(0)
    written = list(csv.DictReader(output))
    assert len(written) == 6 and float(written[-1]["累计净点"]) == pytest.approx(
        sum(r["net"] for r in rows)
    )
    with pytest.raises(ValueError, match="无法复现"):
        audit.reproduce(history, [*rows[:-1], dict(rows[-1], net=99)])
    with pytest.raises(ValueError, match="六轮"):
        audit.reproduce(history, rows[:-1])
