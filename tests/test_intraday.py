"""Closed-minute decisions must be independent of subsequent fills and closes."""

from datetime import datetime, timedelta

import pytest

from quant.intraday import analyze, replay


def minutes(n=20, step=1, start="2026-12-17 09:31:00", price=4000):
    first = datetime.fromisoformat(start)
    return [
        {
            "time": (first + timedelta(minutes=i)).isoformat(" "),
            "open": price + i * step,
            "high": price + i * step + 0.2,
            "low": price + i * step - 0.2,
            "close": price + i * step,
            "volume": 10 if i < 15 else 15,
            "oi": 10000 + i,
        }
        for i in range(n)
    ]


@pytest.mark.parametrize(("step", "side"), [(1, "long"), (-1, "short"), (0, "flat")])
def test_symmetric_bounded_contributions_and_prior_levels(step, side):
    bars = minutes(step=step)
    result = analyze(bars)
    assert result["ready"] and result["side"] == side
    assert result["score"] == step * 100
    assert [f["points"] for f in result["factors"]] == [
        step * n for n in (30, 20, 25, 15, 10)
    ]
    assert all(isinstance(f["value"], str) for f in result["factors"])
    upper, vwap, lower = result["levels"]
    assert upper["price"] == max(b["high"] for b in bars[-16:-1])
    assert lower["price"] == min(b["low"] for b in bars[-16:-1])
    assert vwap["price"] == pytest.approx(
        sum(b["close"] * b["volume"] for b in bars) / sum(b["volume"] for b in bars),
        abs=0.0001,
    )


def test_empty_incomplete_zero_volume_and_flat_decisions():
    for bars in ([], minutes(19), [dict(b, volume=0) for b in minutes()]):
        result = analyze(bars)
        assert not result["ready"]
        assert result["side"] == "flat" and not result["score"]
    assert replay([], 0)["asof"] is None
    flat = replay(minutes(30, 0), 0.2)
    assert flat["windows"] == 2 and flat["samples"] == 0
    assert flat["days"] == 1 and flat["net"] == 0


@pytest.mark.parametrize(
    "start",
    [
        "2026-12-17 11:12:00",  # one missing minute since 11:10
        "2026-12-17 13:01:00",  # lunch
        "2026-12-18 09:31:00",  # overnight
    ],
)
def test_gap_resets_all_factors_and_prevents_cross_gap_trades(start):
    a = minutes(20, 1, "2026-12-17 10:51:00", price=3500)
    b = minutes(19, -1, start)
    assert not analyze(a + b)["ready"]
    assert replay(a + b, 1)["windows"] == 0
    assert analyze(a + b) == analyze(b)


def test_lunch_resets_vwap_and_a_real_gap_excludes_missing_exit():
    morning = minutes(24, 1, "2026-12-17 11:07:00", price=5000)
    afternoon = minutes(25, -1, "2026-12-17 13:01:00")
    assert analyze(morning + afternoon) == analyze(afternoon)
    assert replay(morning + afternoon, 1) == replay(afternoon, 1)
    missing = afternoon[:22] + afternoon[23:]
    assert replay(missing, 0)["windows"] == 0


def test_next_open_to_fifth_close_not_decision_close_and_no_leakage():
    bars = minutes(25)
    # Huge adverse gap and reversal must not change the earlier long signal.
    bars[20].update(open=3990, low=3990)
    bars[24].update(close=3988, low=3988)
    assert analyze(bars[:20])["side"] == "long"
    assert replay(bars[:-1], 0)["samples"] == 0
    result = replay(bars, 0.5)
    assert result["long"] == {"samples": 1, "wins": 0, "net": -2.5}
    assert result["short"]["samples"] == 0
    assert result["asof"] == bars[-1]["time"]
    # A partial future window cannot alter completed decisions.
    extended = replay(bars + minutes(29)[25:], 0.5)
    for key in ("windows", "samples", "wins", "net", "long", "short"):
        assert result[key] == extended[key]


def test_non_overlapping_windows_both_sides_and_round_trip_cost_once():
    up = minutes(30)
    down = minutes(26, -1, "2026-12-18 09:31:00")
    result = replay(up + down, 0.4)
    assert result["windows"] == result["samples"] == result["wins"] == 3
    assert result["days"] == 2
    assert result["long"] == {"samples": 2, "wins": 2, "net": 7.2}
    assert result["short"] == {"samples": 1, "wins": 1, "net": 3.6}
    assert result["net"] == 10.8
    equal = replay(up + down, 4)
    assert equal["net"] == equal["wins"] == 0


def test_no_fill_without_traded_volume_at_either_end():
    bars = minutes(30)
    bars[20]["volume"] = bars[29]["volume"] = 0
    result = replay(bars, 1)
    assert result["windows"] == 2 and result["samples"] == 0


@pytest.mark.parametrize("cost", [-0.01, True, float("nan"), float("inf"), "1"])
def test_bad_cost(cost):
    with pytest.raises(ValueError):
        replay(minutes(), cost)


@pytest.mark.parametrize(
    "patch",
    [
        {"time": "2026-12-17 09:49:00"},  # duplicate
        {"time": "2026-12-17 12:17:00"},
        {"time": "2026-12-17 09:50:02"},
        {"high": 3000},
        {"oi": -1},
        {"volume": float("nan")},
        {"close": True},
    ],
)
def test_bad_input_is_rejected(patch):
    bars = minutes()
    bars[-1].update(patch)
    with pytest.raises(ValueError):
        analyze(bars)
    with pytest.raises(ValueError):
        replay(bars, 0)


def test_unusual_volume_range_and_open_interest_use_prior_baselines():
    bars = minutes()
    assert not analyze(bars)["alerts"]
    bars[-1].update(close=4030, high=4031, volume=100, oi=9600)
    assert [a["key"] for a in analyze(bars)["alerts"]] == ["volume", "jump", "interest"]
    assert not analyze(bars[1:])["alerts"]
