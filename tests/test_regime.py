"""Offline directional-model tests. All price paths and fills are synthetic."""

from copy import deepcopy
from datetime import datetime, timedelta
from math import sqrt

import pytest

from quant import intraday, regime, twoday

DATES = twoday.sessions("CFFEX", "2026-12-18", 122)
DEVELOP, HOLDOUT = DATES[:-2], DATES[-2:]
KEY = "25-4-8-1"
FEES = {"open": 0.92, "close": 2.99, "tick": 0.2, "slip": 1}


def segment(ticks, start="09:30"):
    origin = datetime.fromisoformat(f"{HOLDOUT[0]} {start}")
    return [
        {
            "time": (origin + timedelta(minutes=i)).isoformat(" "),
            "open": 4000 + t / 5,
            "close": 4000 + t / 5,
            "high": 4000 + (t + 1) / 5,
            "low": 4000 + (t - 1) / 5,
            "volume": 50,
            "oi": 15000,
        }
        for i, t in enumerate(ticks, 1)
    ]


@pytest.mark.parametrize(
    "sign,side,trend",
    [(1, "long", "上升趋势"), (-1, "short", "下降趋势")],
)
def test_trend_waits_for_a_pullback_and_does_not_chase(sign, side, trend):
    move = segment([i * sign for i in range(20)])
    f = regime.features(move)
    assert regime.market(f, KEY) == trend
    assert regime.decision(f, side, KEY) is None
    pulled = segment([i * sign for i in [*range(17), 14, 11, 12]])
    turn = regime.features(pulled)
    assert regime.market(turn, KEY) == trend
    assert regime.decision(turn, side, KEY) == "趋势回调"
    for change in (
        {"distance": 2.01},
        {"distance": -0.51},
        {"turn": 1.61},
        {"turn": 0.09},
    ):
        assert regime.decision(turn | change, side, KEY) is None
    assert regime.features(pulled[:19]) is None
    pulled[-1]["volume"] = 0
    assert regime.features(pulled) is None
    assert regime.decision(None, side, KEY) is None


@pytest.mark.parametrize("sign,side", [(1, "long"), (-1, "short")])
def test_range_turn_needs_stretch_and_room_before_the_mean(sign, side):
    ticks = [1, -1] * 9 + [-4, -2]
    bars = segment([t * sign for t in ticks])
    bars[5].update(high=4001.2, low=3998.8)
    f = regime.features(bars)
    # The move stays within the earlier channel rather than breaching it.
    assert regime.market(f, KEY) == "震荡"
    assert regime.decision(f, side, KEY) == "震荡反转"
    assert regime.decision(f | {"stretch": 0.79}, side, KEY) is None
    assert regime.decision(f | {"distance": 0.26}, side, KEY) is None


@pytest.mark.parametrize("sign,side,old", [(1, "long", "short"), (-1, "short", "long")])
def test_failed_breakout_can_reverse_the_original_side(sign, side, old):
    bars = segment([-sign * i for i in [*range(19), 16]])
    assert intraday._score(bars)["side"] == old
    f = regime.features(bars)
    assert regime.decision(f, old, KEY) is None
    assert regime.decision(f, side, KEY) == "假突破反转"
    obs = [(bars[-1]["time"], f, old, 4000, 4000 + sign * 5)]
    base, tapes = regime._tapes(obs, side, FEES, [KEY])
    assert not base and tapes[KEY][0]["gross"] == 5
    other, opposite = regime._tapes(obs, old, FEES, [KEY])
    assert other[0]["gross"] == -5 and not opposite[KEY]
    # A bar breaching both channel edges has no known intrabar ordering.
    bars[-1]["high" if sign > 0 else "low"] = 4000 + sign * 2
    assert regime.features(bars)["wick"] == 0
    assert regime.decision(regime.features(bars), side, KEY) is None
    outside = segment([-sign * i for i in [*range(18), 21, 20]])
    assert regime.features(outside)["wick"] == 0


@pytest.mark.parametrize(
    "side,exit_price,entry_fill,exit_fill,stress_entry,stress_exit",
    [
        ("long", 4003, 4000.2, 4002.8, 4000.4, 4002.6),
        ("short", 3997, 3999.8, 3997.2, 3999.6, 3997.4),
    ],
)
def test_adverse_fills_and_fees_are_applied_once_per_leg(
    side, exit_price, entry_fill, exit_fill, stress_entry, stress_exit
):
    trade = regime.trade(side, 4000, exit_price, "09:50", "趋势回调", FEES)
    fee = (0.92 * entry_fill + 2.99 * exit_fill) / 10000
    stress_fee = (0.92 * stress_entry + 2.99 * stress_exit) / 10000
    assert trade["gross"] == 3 and trade["slippage"] == 0.4
    assert trade["fees"] == round(fee, 8)
    assert trade["net"] == round(3 - fee - 0.4, 8)
    assert trade["stress"] == round(3 - stress_fee - 0.8, 8)
    two_ticks = regime.trade(
        side, 4000, exit_price, "09:50", "趋势回调", dict(FEES, slip=2)
    )
    assert two_ticks["net"] == trade["stress"]


@pytest.mark.parametrize(
    "update",
    [
        {"open": -1},
        {"close": float("nan")},
        {"open": True},
        {"slip": 0},
        {"slip": 1.2},
        {"tick": 1},
        {"slip": float("inf")},
    ],
)
def test_invalid_rates_and_slippage_cannot_manufacture_a_profit(update):
    with pytest.raises(ValueError):
        regime.trade("short", 4000, 4000, "09:50", "趋势回调", FEES | update)


def test_invalid_direction_and_price_fail_closed():
    with pytest.raises(ValueError):
        regime.decision(None, "flat", KEY)
    for side, entry, close in [
        ("flat", 4000, 4000),
        ("long", 0, 4000),
        ("short", 4000, float("nan")),
    ]:
        with pytest.raises(ValueError):
            regime.trade(side, entry, close, "09:50", "趋势回调", FEES)


def test_net_wins_are_distinct_from_correct_direction_and_drawdown_is_chronological():
    trades = [
        regime.trade("long", 4000, 4000 + move, str(i), "趋势回调", FEES)
        for i, move in enumerate([5, 1, -2, 5])
    ]
    stats = regime.metrics(trades)
    assert stats["samples"] == 4 and stats["correct"] == 3 and stats["wins"] == 2
    assert stats["drawdown"] == pytest.approx(-trades[1]["net"] - trades[2]["net"])
    assert stats["types"] == {"趋势回调": 4}
    assert stats["net"] == pytest.approx(
        stats["gross"] - stats["fees"] - stats["slippage"]
    )


def full_day():
    return segment(range(120)) + segment(range(0, -120, -1), start="13:00")


def test_observations_use_only_closed_prefix_and_skip_empty_fills():
    bars = full_day()
    before = regime.observations(bars, HOLDOUT[:1])
    assert len(before) == 40
    assert [before[i][0][11:16] for i in (0, 19, 20, 39)] == [
        "09:50",
        "11:25",
        "13:20",
        "14:55",
    ]
    bars[20].update(open=3995, low=3995)
    bars[24].update(close=4011, high=4011)
    bars[25]["volume"] = 0
    bars[39]["volume"] = 0
    after = regime.observations(bars, HOLDOUT[:1])
    assert before[0][:3] == after[0][:3]
    assert after[0][3:] == (3995, 4011)
    assert len(after) == 37
    assert after[-20:] == before[-20:]
    for side in ("long", "short"):
        raw, _ = regime._tapes(after, side, FEES, [KEY])
        reference = intraday.replay(bars, 0)[side]
        assert regime.metrics(raw)["gross"] == reference["net"]
        assert len(raw) == reference["samples"]


def test_incomplete_or_falsely_padded_days_are_rejected():
    bars = full_day()
    with pytest.raises(ValueError):
        regime.observations(bars[:-1], HOLDOUT[:1])
    bars[50] = bars[51]
    with pytest.raises(ValueError):
        regime.observations(bars, HOLDOUT[:1])
    with pytest.raises(ValueError):
        regime.walk([], DATES, FEES)


def test_rank_uses_day_clusters_and_requires_enough_active_dates():
    rows = [
        {"time": day + " 09:50:00", "stress": s} for day in DATES[:30] for s in (5, -1)
    ]
    assert regime._rank(rows) == 2
    assert regime._rank(rows[:-1]) is None
    assert regime._rank(rows[2:] + rows[-2:]) is None
    # Identical trade distribution, now all losses are on the same 15 days.
    clustered = [dict(r, stress=-1 if i < 30 else 5) for i, r in enumerate(rows)]
    assert regime._rank(clustered) == pytest.approx(2 - 3 / sqrt(29))


def synthetic_observations(days, *, bad_first_long=False):
    """Three strong reversals and one marginal wick per side each day.

    The weak wick changes from helpful to harmful on day 61 for longs,
    and vice versa for shorts. The old signal takes only a losing window.
    """
    obs = []
    for day in days:
        early = day < DEVELOP[60]
        for side, sign, hour in (("long", 1, 10), ("short", -1, 14)):
            weak = 10 if early == (sign == 1) else -5
            strong = 5
            if bad_first_long and sign == 1:
                strong = -1 if day == HOLDOUT[0] else 10
            for i, gross in enumerate([strong, strong, strong, weak, -5]):
                f = {
                    "eff": 0.2,
                    "delta": 0.3,
                    "sign": sign,
                    "dip": 0,
                    "wick": 0.6 if i < 3 else 0.2,
                    "turn": 0 if i == 4 else 0.5,
                    "stretch": 0,
                    "distance": 0,
                }
                time = f"{day} {hour}:{5 * i:02d}:00"
                old = side if i == 4 else "flat"
                obs.append((time, f, old, 4000, 4000 + sign * gross))
    return obs


@pytest.fixture
def frozen(monkeypatch):
    monkeypatch.setattr(
        regime, "observations", lambda bars, dates: synthetic_observations(dates)
    )
    fees = FEES.copy()
    model = regime.walk([], DEVELOP, fees)
    fees["close"] = 99
    assert model["fees"] == FEES
    return model


def test_five_forward_folds_and_final_selection_are_side_specific(frozen):
    for side, initial, final in [("long", 0.1, 0.4), ("short", 0.4, 0.1)]:
        model = frozen[side]
        assert len(model["folds"]) == 5
        for i, fold in enumerate(model["folds"]):
            start = i * 12
            assert (fold["trainStart"], fold["trainEnd"]) == (
                DATES[start],
                DATES[start + 59],
            )
            assert (fold["start"], fold["end"]) == (
                DATES[start + 60],
                DATES[start + 71],
            )
        assert regime.RULES[model["folds"][0]["rule"]][-1] == initial
        assert regime.RULES[model["rule"]][-1] == final
        assert model["train"]["samples"] == 60 * (3 if side == "long" else 4)
        assert model["roll"]["samples"] == sum(
            f["stats"]["samples"] for f in model["folds"]
        )
        assert model["rollBaseline"]["samples"] == 60
        assert model["positive"] == 5
    assert frozen["end"] == DATES[-3]


def test_extreme_future_loss_changes_fold_returns_but_not_prior_selection(
    frozen, monkeypatch
):
    obs = synthetic_observations(DEVELOP)
    # Only the first validation day's marginal long wick is different. The
    # outlier would reverse the ranking if the next day leaked into training.
    i = next(i for i, row in enumerate(obs) if row[0] == DEVELOP[60] + " 10:15:00")
    obs[i] = (*obs[i][:-1], 3600)
    monkeypatch.setattr(regime, "observations", lambda *args: obs)
    changed = regime.walk([], DEVELOP, FEES)
    before = frozen["long"]["folds"][0]
    after = changed["long"]["folds"][0]
    assert after["rule"] == before["rule"]
    assert after["stats"]["gross"] == before["stats"]["gross"] - 395
    assert changed["long"]["folds"][1]["rule"] != frozen["long"]["folds"][1]["rule"]
    assert changed["short"] == frozen["short"]


def test_validation_never_reselects_and_requires_each_day_profitable(
    frozen, monkeypatch
):
    saved = deepcopy(frozen)
    monkeypatch.setattr(regime, "_select", lambda *args: pytest.fail("holdout refit"))
    passed = regime.validate(frozen, [], HOLDOUT)
    assert all(passed[s]["passed"] for s in regime.SIDES)
    assert len(passed["long"]["trades"]) == 6 and len(passed["short"]["trades"]) == 8
    monkeypatch.setattr(
        regime,
        "observations",
        lambda bars, days: synthetic_observations(days, bad_first_long=True),
    )
    failed = regime.validate(frozen, [], HOLDOUT)
    assert failed["long"]["test"]["stress"] > 0
    assert failed["long"]["days"][0]["net"] < 0
    assert not failed["long"]["passed"] and failed["long"]["reasons"] == [
        "留出两天未逐日盈利"
    ]
    assert failed["short"] == passed["short"]
    assert failed["long"]["rule"] == saved["long"]["rule"]
    assert frozen == saved


def test_validation_rejects_overlapping_or_skipped_holdout(frozen, monkeypatch):
    monkeypatch.setattr(
        regime, "observations", lambda *args: pytest.fail("read leaked dates")
    )
    for dates in [DATES[-3:-1], HOLDOUT[:1], [HOLDOUT[0], "2026-12-21"]]:
        with pytest.raises(ValueError):
            regime.validate(frozen, [], dates)


def test_one_failed_fold_cannot_be_hidden_by_positive_aggregate(frozen):
    frozen["short"]["folds"][2]["error"] = "压力成本后未盈利"
    result = regime.validate(frozen, [], HOLDOUT)
    assert result["long"]["passed"]
    assert not result["short"]["passed"]
    assert result["short"]["reasons"] == ["1 个滚动验证段未通过"]


@pytest.mark.parametrize("change", [{"samples": 5}, {"stress": 0}, {"mean": 1}])
def test_insufficient_count_zero_stress_or_tied_mean_fail(change):
    base = {"samples": 3, "mean": 1}
    candidate = {"samples": 6, "stress": 1, "mean": 2}
    assert not regime.failure(candidate, base, 6)
    assert regime.failure(candidate | change, base, 6)
