"""Matched paths, intraday and historical commission, and signed cost limits."""

from copy import deepcopy

import pytest

from quant import regime
from quant import swing_cost as cost


@pytest.mark.parametrize("side,sign", [("long", 1), ("short", -1)])
@pytest.mark.parametrize("overnight,rate", [(True, 0.78), (False, 2.99)])
def test_fees_on_adverse_prices_and_extra_tick_per_leg(side, sign, overnight, rate):
    fees = dict(cost.DEFAULT, overnight=0.78)
    exit_price = 4000 + sign * 7
    trade = cost.fill(side, 4000, exit_price, overnight, fees, 300, 2)
    assert trade["gross"] == 4200
    assert trade["slippage"] == 240
    assert trade["stressSlippage"] == 480
    assert trade["openFee"] == pytest.approx((4000 + sign * 0.2) * 0.92 * 600 / 10000)
    assert trade["closeFee"] == pytest.approx(
        (exit_price - sign * 0.2) * rate * 600 / 10000
    )
    assert trade["feeZeroSlip"] == pytest.approx(
        (4000 * 0.92 + exit_price * rate) * 600 / 10000
    )
    stressed_fee = (
        ((4000 + sign * 0.4) * 0.92 + (exit_price - sign * 0.4) * rate) * 600 / 10000
    )
    assert trade["stress"] == pytest.approx(4200 - 480 - stressed_fee)
    assert trade["slipStep"] == pytest.approx(trade["net"] - trade["stress"])
    assert trade["net"] == pytest.approx(
        4200 - 240 - trade["openFee"] - trade["closeFee"]
    )
    assert (
        trade["stress"]
        == cost.fill(side, 4000, exit_price, overnight, dict(fees, slip=2), 300, 2)[
            "net"
        ]
    )


def test_fee_schedule_has_separate_overnight_rate_and_requires_it():
    assert cost.DEFAULT == {**regime.DEFAULT, "overnight": 0.92}
    for fees in [
        regime.DEFAULT,
        dict(cost.DEFAULT, open=-1),
        dict(cost.DEFAULT, slip=0),
        dict(cost.DEFAULT, overnight=0),
        dict(cost.DEFAULT, overnight=True),
        dict(cost.DEFAULT, overnight=float("nan")),
        dict(cost.DEFAULT, tick=1),
    ]:
        with pytest.raises(ValueError):
            cost.validate_fees(fees)
    check = cost.validate_fees(cost.DEFAULT)
    check["overnight"] = 1
    assert cost.DEFAULT["overnight"] == 0.92


@pytest.mark.parametrize(
    "field,value",
    [
        ("side", "flat"),
        ("overnight", 1),
        ("entry", False),
        ("exit_price", float("inf")),
        ("exit_price", 0.2),
        ("lots", 0),
        ("lots", True),
        ("lots", 1.5),
        ("multiplier", -1),
    ],
)
def test_invalid_execution_inputs_fail(field, value):
    values = {
        "side": "long",
        "entry": 4000,
        "exit_price": 4001,
        "overnight": False,
        "fees": cost.DEFAULT,
        "multiplier": 300,
        "lots": 1,
    }
    with pytest.raises(ValueError):
        cost.fill(**(values | {field: value}))


def test_points_weight_lots_and_remove_individual_multipliers():
    rows = [
        cost.fill("long", 4000, 4004, False, cost.DEFAULT, 300),
        cost.fill("short", 6000, 6001, True, cost.DEFAULT, 200, 3),
    ]
    report = cost.analysis(iter(rows))
    assert (report["samples"], report["lots"]) == (2, 4)
    assert report["grossPts"] == (4 - 3) / 4
    assert report["slippagePts"] == 0.4
    assert report["netPts"] == pytest.approx(report["grossPts"] - report["costPts"])
    assert report["coverage"] == pytest.approx(report["gross"] / report["cost"])
    assert report["needPts"] == -report["netPts"]


@pytest.mark.parametrize("side,sign", [("long", 1), ("short", -1)])
def test_signed_ceilings_solve_break_even_including_fee_change(side, sign):
    for move in (-1, 0.2, 1, 4):
        trade = cost.fill(side, 4000, 4000 + sign * move, False, cost.DEFAULT, 300)
        result = cost.analysis([trade])
        assert result["gross"] - result["fees"] * result["feeRatio"] - result[
            "slippage"
        ] == pytest.approx(0)
        ticks = result["slipCapTicks"]
        entry = 4000 + sign * ticks * 0.2
        exit_price = 4000 + sign * (move - ticks * 0.2)
        fees = (entry * 0.92 + exit_price * 2.99) / 10000
        assert sign * (exit_price - entry) - fees == pytest.approx(0, abs=1e-9)
        assert (result["feeRatio"] < 0) == (move < 0.4)
        assert (ticks < 0) == (move < 1.5)
        assert result["needPts"] == max(0, -result["netPts"])
        assert result["zeroSlipNet"] == pytest.approx(trade["net"] + trade["slipStep"])


@pytest.mark.parametrize("side", ["long", "short"])
@pytest.mark.parametrize("multiplier", [200, 300])
def test_reconstruct_prior_book_matches_fills_preserves_summary(side, multiplier):
    fees = dict(regime.DEFAULT, slip=2)
    trades = [(4000, 4001.2, 1), (4003.2, 4010, 2), (4004, 4002.2, 4)]
    rows = [
        cost.fill(side, start, end, False, dict(fees, overnight=0.92), multiplier, n)
        for start, end, n in trades
    ]
    expected = cost.analysis(rows)
    originals = [
        regime.trade(side, start, end, "", "", fees) for start, end, _ in trades
    ]
    stats = {"samples": len(rows), "maxLots": 4, "types": {"a": 3}}
    for k in ("gross", "fees", "slippage", "net", "stress"):
        stats[k] = round(
            sum(
                r[k] * n * multiplier
                for r, (_, _, n) in zip(originals, trades, strict=True)
            ),
            6,
        )
    saved = deepcopy(stats)
    report = cost.prior(stats, side, fees, multiplier)
    assert saved == stats and all(report[k] == v for k, v in saved.items())
    for k, v in expected.items():
        assert report[k] == pytest.approx(v, abs=1e-8)
    with pytest.raises(ValueError):
        cost.prior(dict(stats, slippage=stats["slippage"] + 1), side, fees, multiplier)


def test_empty_book_is_not_an_observed_zero_return():
    empty = cost.analysis([])
    assert empty["samples"] == empty["lots"] == empty["net"] == 0
    assert all(
        empty[k] is None
        for k in (
            "grossPts",
            "costPts",
            "netPts",
            "needPts",
            "feeRatio",
            "slipCapTicks",
            "coverage",
        )
    )
    archived = cost.prior(regime.metrics([]), "long", regime.DEFAULT, 300)
    assert all(archived[k] == v for k, v in empty.items())
