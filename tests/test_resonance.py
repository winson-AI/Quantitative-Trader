"""Offline checks using synthetic CFFEX minutes and controlled walk-forward fills."""

from copy import deepcopy
from datetime import datetime, timedelta
from math import sqrt

import pytest

from quant import regime, twoday
from quant import resonance as r

DATES = twoday.sessions("CFFEX", "2026-12-18", 242)
DEVELOP, HOLDOUT = DATES[:-2], DATES[-2:]
TREND = "trend-2-15-1-15"
FADE = "fade-3-35-2-60"
FEES = regime.DEFAULT.copy()
DIRECTIONS = [("long", 1), ("short", -1)]


def segment(sign=1, start="09:30", fade=False):
    origin = datetime.fromisoformat(f"{HOLDOUT[0]} {start}")
    # The 60th close confirms either a pullback or a reversal.
    ticks = [*range(59, 1, -1), -3, -1] if fade else [*range(-59, -1), -6, -3]
    bars = []
    for i, tick in enumerate(ticks + [0] * 60, 1):
        price = 4000 + sign * tick / 5
        bars.append(
            {
                "time": (origin + timedelta(minutes=i)).isoformat(" "),
                "open": price,
                "close": price,
                "high": price + 0.4,
                "low": price - 0.4,
                "volume": 40,
                "oi": 10000,
            }
        )
    return bars


@pytest.mark.parametrize("side,sign", DIRECTIONS)
@pytest.mark.parametrize(
    "key,points,kind",
    [(TREND, [2.2, 5.2, 11.2], "共振回调"), (FADE, [-3, -6, -12], "共振反转")],
)
def test_closed_15_30_60_minute_moves_and_required_hour_vote(
    side, sign, key, points, kind
):
    bars = segment(sign, fade=key == FADE)[:60]
    assert r.features(bars[:-1]) is None
    f = r.features(bars)
    assert f["time"] == bars[-1]["time"]
    assert f["points"] == [sign * p for p in points]
    assert f["atr"] == pytest.approx(11.8 / 14)
    assert f["moves"] == pytest.approx(
        [
            sign * p / (f["atr"] * sqrt(n))
            for p, n in zip(points, (15, 30, 60), strict=True)
        ]
    )
    assert r.decision(f, side, key) == kind
    assert not r.decision(f | {"turn": -f["turn"]}, side, key)
    assert not r.decision(f | {"moves": [*f["moves"][:2], 0]}, side, key)
    two = f | {"moves": [0, *f["moves"][1:]]}
    assert bool(r.decision(two, side, key)) == (key == TREND)
    bars[-1]["volume"] = 0
    assert r.features(bars) is None


def test_future_candle_changes_exit_but_not_signal_or_initial_risk():
    bars = segment() + segment(-1, "13:00")
    keys = {s: [TREND] for s in r.SIDES}
    bars[60].update(open=4003, close=4004, high=4010, low=4003)
    before, _ = r.tapes(bars, HOLDOUT[:1], FEES, keys)
    bars[60].update(close=3999, low=3998)
    after, _ = r.tapes(bars, HOLDOUT[:1], FEES, keys)
    win, loss = before["long"][TREND][0], after["long"][TREND][0]
    for field in ("time", "kind", "entry", "initialStop", "initialTarget", "due"):
        assert win[field] == loss[field]
    assert win["time"] == bars[59]["time"]
    assert win["entry"] == 4003
    assert win["exitTime"] == loss["exitTime"] == bars[60]["time"]
    assert win["exit"] == win["initialTarget"]
    assert loss["exit"] == loss["initialStop"]
    assert win["net"] > win["stress"]
    assert after["short"] == before["short"]
    assert before["short"][TREND][0]["time"] == bars[179]["time"]
    bars[60]["volume"] = 0
    skipped, _ = r.tapes(bars, HOLDOUT[:1], FEES, keys)
    assert all(row["time"] != bars[59]["time"] for row in skipped["long"][TREND])


def test_missing_or_duplicated_minute_cannot_become_a_session():
    bars = segment() + segment(start="13:00")
    keys = {s: [TREND] for s in r.SIDES}
    with pytest.raises(ValueError):
        r.tapes(bars[:-1], HOLDOUT[:1], FEES, keys)
    bars[42] = bars[41]
    with pytest.raises(ValueError):
        r.tapes(bars, HOLDOUT[:1], FEES, keys)


def signal(stamp, sign):
    return {
        "time": stamp,
        "atr": 1.0,
        "ranges": [1.0] * 14,
        "turn": sign * 0.5,
        "moves": [sign] * 3,
        "pullLong": 1,
        "pullShort": 1,
        "offset": 0,
    }


@pytest.mark.parametrize("side,sign", DIRECTIONS)
def test_open_gap_precedes_ambiguous_wicks_and_stop_precedes_target(side, sign):
    f = signal(HOLDOUT[0] + " 10:30:00", sign)
    p = r.position(f, side, TREND, 4000, "共振回调")
    assert p["stop"] == 4000 - sign * 1.8
    assert p["target"] == 4000 + sign * 3.2
    # Even on the expiry minute, the open precedes both intrabar extremes.
    bar = {"time": p["due"], "open": 4000, "high": 4005, "low": 3995, "close": 4000}
    assert r.touch(p, bar) == (p["stop"], "止损")
    adverse = 4000 - sign * 4
    assert r.touch(p, bar | {"open": adverse}) == (adverse, "跳空止损")
    assert r.touch(p, bar | {"open": 4000 + sign * 4}) == (p["target"], "目标止盈")


@pytest.mark.parametrize("side,sign", DIRECTIONS)
def test_trailing_line_applies_only_after_peak_bar_closes(side, sign):
    bars = segment(sign)
    f = signal(bars[59]["time"], sign)
    # First bar crosses the future trailing stop but neither original barrier.
    peak, dip = ("high", "low") if sign > 0 else ("low", "high")
    bars[60].update(
        {peak: 4000 + sign * 2.6, dip: 4000 - sign * 0.6, "close": 4000 + sign * 1.8}
    )
    bars[61].update(
        {
            peak: 4000 + sign * 1.8,
            dip: 4000 + sign * 0.4,
            "open": 4000 + sign * 1.6,
            "close": 4000 + sign * 0.6,
        }
    )
    (trade,) = r._simulate(bars, [(60, f)], side, TREND, FEES)
    assert trade["exitTime"] == bars[61]["time"]
    assert trade["exitReason"] == "跟踪止盈"
    assert trade["stop"] == trade["exit"] == 4000 + sign * 0.8
    assert trade["gross"] == 0.8
    assert f["ranges"] == [1.0] * 14


@pytest.mark.parametrize("side,sign", DIRECTIONS)
def test_atr_contraction_tightens_both_levels_and_expansion_never_widens_them(
    side, sign
):
    bars = segment(sign)
    p = r.position(signal(bars[59]["time"], sign), side, TREND, 4000, "共振回调")
    for bar in bars[60:74]:
        r.ratchet(p, bar | {"high": 4000.2, "low": 3999.8}, 4000)
    assert p["stop"] == 4000 - sign * 0.8
    assert p["target"] == 4000 + sign * 1.2
    r.ratchet(p, bars[74] | {"high": 4000.6, "low": 3999.4}, 4000)
    assert p["stop"] == 4000 - sign * 0.8
    assert p["target"] == 4000 + sign * 1.2


@pytest.mark.parametrize("start,end", [("09:30", "11:30"), ("13:00", "15:00")])
@pytest.mark.parametrize("limit", [15, 30, 60])
def test_dense_signals_cannot_overlap_and_late_entries_flatten_at_break(
    start, end, limit
):
    bars = segment(start=start)
    key = f"trend-2-15-1-{limit}"
    signals = [(i, signal(bars[i - 1]["time"], 1)) for i in range(60, 106, 5)]
    rows = list(r._simulate(bars, signals, "long", key, FEES))
    assert [row["time"] for row in rows] == [
        bars[i - 1]["time"] for i in range(60, 106, limit)
    ]
    assert all(
        row["exitTime"] == row["due"] and row["exitReason"] == "到期平仓"
        for row in rows
    )
    (late,) = r._simulate(bars, signals[-1:], "long", key, FEES)
    assert late["exitTime"] == late["due"] == f"{HOLDOUT[0]} {end}:00"


@pytest.mark.parametrize("i", [60, 105])
def test_missing_volume_at_deadline_fails_instead_of_extending_or_skipping_entry(i):
    bars = segment()
    bars[i + 14]["volume"] = 0
    with pytest.raises(ValueError):
        list(
            r._simulate(
                bars, [(i, signal(bars[i - 1]["time"], 1))], "long", TREND, FEES
            )
        )


def fill(side, day, gross, minute=0):
    sign = 1 if side == "long" else -1
    return regime.trade(
        side, 4000, 4000 + sign * gross, f"{day} 14:{minute:02d}:00", "共振回调", FEES
    )


def training_tapes(bars, dates, fees, keys):
    """Reverse the better rule for each direction exactly at the first fold."""
    assert dates == DEVELOP and fees == FEES
    controls = {side: [fill(side, d, 1) for d in dates] for side in r.SIDES}
    tapes = {}
    for side in r.SIDES:
        assert set(keys[side]) == set(r.RULES)
        tapes[side] = {TREND: [], FADE: []}
        for i, day in enumerate(dates):
            prefers_trend = (side == "long") == (i < 120)
            for key, rows in tapes[side].items():
                rows.append(
                    fill(side, day, 5 if prefers_trend == (key == TREND) else 4)
                )
    return tapes, controls


@pytest.fixture
def frozen(monkeypatch):
    monkeypatch.setattr(r, "tapes", training_tapes)
    fees = FEES.copy()
    result = r.walk([], DEVELOP, fees)
    fees["close"] = 99
    assert result["fees"] == FEES
    return result


def test_six_disjoint_forward_windows_then_refit_only_on_last_120_days(frozen):
    assert (frozen["start"], frozen["end"]) == (DEVELOP[0], DEVELOP[-1])
    for side, initial, final in [("long", TREND, FADE), ("short", FADE, TREND)]:
        model = frozen[side]
        assert model["folds"][0]["rule"] == initial
        assert model["rule"] == final
        assert model["horizon"] == r.RULES[final][-1]
        assert model["train"]["samples"] == model["roll"]["samples"] == 120
        assert model["train"]["gross"] == 120 * 5
        assert model["rollBaseline"]["gross"] == 120
        assert len(model["folds"]) == model["positive"] == 6
        for i, fold in enumerate(model["folds"]):
            start = 20 * i
            assert (fold["trainStart"], fold["trainEnd"]) == (
                DATES[start],
                DATES[start + 119],
            )
            assert (fold["start"], fold["end"]) == (
                DATES[start + 120],
                DATES[start + 139],
            )
            assert fold["stats"]["samples"] == 20
            assert not fold["error"]


def test_future_shock_changes_later_selection_but_not_earlier_frozen_rule(
    frozen, monkeypatch
):
    tapes, base = training_tapes([], DEVELOP, FEES, {s: r.RULES for s in r.SIDES})
    tapes["long"][TREND][120] = fill("long", DEVELOP[120], -400)
    monkeypatch.setattr(r, "tapes", lambda *args: (tapes, base))
    changed = r.walk([], DEVELOP, FEES)
    old = frozen["long"]["folds"]
    new = changed["long"]["folds"]
    assert new[0]["rule"] == old[0]["rule"]
    assert new[0]["stats"]["gross"] == old[0]["stats"]["gross"] - 404
    assert new[1]["rule"] != old[1]["rule"]
    assert changed["short"] == frozen["short"]


@pytest.fixture
def holdout(monkeypatch, frozen):
    rows = {
        s: [fill(s, d, 5, minute) for d in HOLDOUT for minute in (0, 15, 30)]
        for s in r.SIDES
    }
    base = {s: [fill(s, d, 1) for d in HOLDOUT] for s in r.SIDES}

    def evaluate(bars, dates, fees, keys):
        assert dates == HOLDOUT and fees == FEES
        assert keys == {"long": [FADE], "short": [TREND]}
        return {s: {keys[s][0]: rows[s]} for s in r.SIDES}, base

    monkeypatch.setattr(r, "tapes", evaluate)
    monkeypatch.setattr(regime, "_select", lambda *args: pytest.fail("holdout refit"))
    return rows, base


def test_two_day_gate_never_reselects_and_each_direction_must_pass_both_days(
    frozen, holdout
):
    saved = deepcopy(frozen)
    result = r.validate(frozen, [], HOLDOUT)
    assert all(result[s]["passed"] for s in r.SIDES)
    assert all(result[s]["test"]["samples"] == 6 for s in r.SIDES)
    rows, _ = holdout
    rows["long"][:3] = [fill("long", HOLDOUT[0], 1, m) for m in (0, 15, 30)]
    failed = r.validate(frozen, [], HOLDOUT)
    assert failed["long"]["test"]["stress"] > 0
    assert failed["long"]["days"][0]["net"] < 0
    assert failed["long"]["reasons"] == ["留出两天未逐日盈利"]
    assert not failed["long"]["passed"]
    assert failed["short"] == result["short"]
    assert frozen == saved


@pytest.mark.parametrize(
    "issue", ["count", "stress", "benchmark", "train", "roll", "fold"]
)
def test_single_failed_gate_cannot_be_hidden_by_another_period_or_side(
    frozen, holdout, issue
):
    rows, base = holdout
    if issue == "count":
        rows["short"].pop()
    elif issue == "stress":
        rows["short"] = [
            fill("short", d, 2.2, minute) for d in HOLDOUT for minute in (0, 15, 30)
        ]
    elif issue == "benchmark":
        base["short"] = rows["short"].copy()
    elif issue == "fold":
        frozen["short"]["folds"][4]["error"] = "压力成本后未盈利"
    else:
        frozen["short"][issue]["stress"] = 0
    result = r.validate(frozen, [], HOLDOUT)
    assert result["long"]["passed"]
    assert not result["short"]["passed"]
    assert len(result["short"]["reasons"]) == 1
    assert all(d["net"] > 0 for d in result["short"]["days"])


def test_reject_bad_date_ranges_before_simulating_or_accessing_holdout(monkeypatch):
    monkeypatch.setattr(r, "tapes", lambda *args: pytest.fail("bad window was read"))
    for dates in (DEVELOP[:-1], DATES):
        with pytest.raises(ValueError):
            r.walk([], dates, FEES)
    for dates in (HOLDOUT[:1], DATES[-3:-1], HOLDOUT[::-1], [HOLDOUT[0], "2026-12-21"]):
        with pytest.raises(ValueError):
            r.validate({"end": DEVELOP[-1]}, [], dates)
