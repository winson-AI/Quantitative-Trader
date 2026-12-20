"""Exchange-local date windows and uninterrupted two-session performance."""

from datetime import datetime
from math import sin

import pytest

from quant.strategies import analyze
from quant.twoday import daily, due, next_date, sessions


@pytest.mark.parametrize("market", ["CN", "CFFEX"])
def test_spring_festival_closures_and_makeup_weekends(market):
    assert sessions(market, "2026-02-23") == ["2026-02-12", "2026-02-13"]
    assert sessions(market, "2026-02-24") == ["2026-02-13", "2026-02-24"]
    assert not due(market, "2026-02-13", "2026-02-24")
    assert due(market, "2026-02-13", "2026-02-25")
    assert next_date(market, "2026-02-13") == "2026-02-25"
    assert next_date(market, "2026-02-14") == "2026-02-25"
    assert next_date(market, "2025-12-31") == "2026-01-06"


def test_nyse_early_closes_count_but_holidays_do_not():
    assert sessions("US", "2026-11-29", 3) == ["2026-11-24", "2026-11-25", "2026-11-27"]
    assert not due("US", "2026-11-25", "2026-11-29")
    assert due("US", "2026-11-25", "2026-11-30")
    assert next_date("US", "2026-11-25") == "2026-11-30"
    assert next_date("US", "2026-12-24") == "2026-12-29"
    assert next_date("CN", "2026-12-24") == "2026-12-28"
    assert sessions("US", "2026-12-25") == ["2026-12-23", "2026-12-24"]


@pytest.mark.parametrize(
    "market,before,first,second",
    [
        ("US", "2024-12-31", "2025-01-02", "2025-01-03"),
        ("CN", "2020-12-31", "2021-01-04", "2021-01-05"),
        ("CFFEX", "2020-12-31", "2021-01-04", "2021-01-05"),
    ],
)
def test_empty_first_run_calendar_coverage_and_no_duplicate_run(
    market, before, first, second
):
    assert not due(market, "", "")
    assert not due(market, "", first)
    assert due(market, "", second)
    assert not due(market, "2026-12-18", "2026-12-20")
    assert not due(market, "2026-12-18", "2026-12-17")
    assert due(market, "2026-12-17", "2026-12-21")
    assert sessions(market, first, 3) == []
    assert sessions(market, "2029-01-03") == []
    assert next_date(market, "") == next_date(market, "2029-01-01") == ""
    assert next_date(market, before) == ""
    assert next_date(market, "2028-12-28" if market == "US" else "2027-12-30") == ""


def test_three_year_cffex_history_and_china_makeup_weekends():
    dates = sessions("CFFEX", "2026-12-16", 725)
    assert dates[0] == "2023-12-19" and dates[-1] == "2026-12-16"
    assert len([day for day in dates if day.startswith("2024-")]) == 242
    for market in ("CFFEX", "CN"):
        assert sessions(market, "2023-10-09") == ["2023-09-28", "2023-10-09"]
        assert sessions(market, "2024-01-02") == ["2023-12-29", "2024-01-02"]
        assert sessions(market, "2024-02-19") == ["2024-02-08", "2024-02-19"]
        assert sessions(market, "2024-10-08") == ["2024-09-30", "2024-10-08"]
        assert next_date(market, "2024-12-31") == "2025-01-03"


def test_five_year_cffex_sessions_extend_without_changing_three_year_window():
    days = sessions("CFFEX", "2026-12-16", 1210)
    assert days[0] == "2021-12-20" and days[484] == "2023-12-18"
    assert len([d for d in days if d.startswith("2022-")]) == 242
    assert days[485:] == sessions("CFFEX", "2026-12-16", 725)
    assert sessions("CFFEX", "2021-02-18") == ["2021-02-10", "2021-02-18"]
    assert sessions("CFFEX", "2021-10-09") == ["2021-09-30", "2021-10-08"]
    assert sessions("CFFEX", "2022-01-04") == ["2021-12-31", "2022-01-04"]
    assert sessions("CFFEX", "2022-02-07") == ["2022-01-28", "2022-02-07"]
    assert sessions("CFFEX", "2022-10-10") == ["2022-09-30", "2022-10-10"]


@pytest.mark.parametrize(
    "wrong", ["2026-02-30", "20261218", "2026-12-18T00:00:00", "2026-W22-1"]
)
def test_dates_must_be_real_iso_calendar_dates(wrong):
    with pytest.raises(ValueError):
        sessions("CN", wrong)
    with pytest.raises(ValueError):
        due("US", wrong, "2026-12-18")
    with pytest.raises(ValueError):
        next_date("CFFEX", wrong)
    with pytest.raises(ValueError):
        daily([], "trend", 0, {}, {}, "CN", wrong)


def test_invalid_market_and_count():
    with pytest.raises(ValueError):
        sessions("XX", "2026-11-29")
    for count in (-1, True, 1.5):
        with pytest.raises(ValueError):
            sessions("US", "2026-11-29", count)
    assert sessions("CN", "2026-11-29", 0) == []


def _bars(prices, market="CN", through="2026-12-18"):
    days = sessions(market, through, len(prices))
    return [
        {"date": d, "open": p, "high": p, "low": p, "close": p, "volume": 1}
        for d, p in zip(days, prices, strict=True)
    ]


def test_held_position_keeps_gap_and_exit_cost_without_rebuying():
    # Long at 110 before the measured dates. The corrected rule's one-day
    # timer signals an exit for the first measured open, 115, net of 1%.
    bars = _bars([100] * 79 + [110, 110, 121, 108.9])
    bars[-2].update(open=115, low=115)
    result = daily(bars, "breakout", 100, {}, {"max_hold": 1}, "CN", "2026-12-20")
    assert result["dates"] == ["2026-12-17", "2026-12-18"]
    assert result["before"] == {
        "return_pct": -1,
        "drawdown_pct": -10,
        "trades": 0,
        "per_day": [10, -10],
    }
    assert result["after"] == {
        "return_pct": 3.5,
        "drawdown_pct": 0,
        "trades": 1,
        "per_day": [3.5, 0],
    }
    assert result["delta_pct"] == 4.5


def test_minimum_warmup_and_pending_final_signal():
    bars = _bars([100] * 80 + [110, 90])
    bars[-1].update(open=100, high=100)
    result = daily(bars, "breakout", 100, {}, {}, "CN", "2026-12-18")
    assert result["before"] == result["after"]
    assert result["delta_pct"] == 0
    before = result["before"]
    assert before["trades"] == 1  # last close signals exit but no next open yet
    assert before["per_day"] == [0, round((90 / 101 - 1) * 100, 6)]
    assert before["return_pct"] == before["drawdown_pct"] == before["per_day"][1]


@pytest.mark.parametrize(
    ("market", "through"),
    [("CN", "2026-10-08"), ("US", "2026-11-27"), ("CFFEX", "2026-02-24")],
)
@pytest.mark.parametrize("rule", ["trend", "breakout", "reversion"])
def test_history_consistency_and_no_future_prices(market, through, rule):
    bars = _bars([100 + 5 * sin(i / 3) for i in range(160)], market, through)
    settings = {"max_hold": 4, "stop_loss": 1.5}
    result = daily(bars, rule, 15, {}, settings, market, through)
    next_day = next_date(market, through)
    future = dict(bars[-1], date=next_day, high=99999, close=99999)
    assert daily(bars + [future], rule, 15, {}, settings, market, through) == result
    assert result["dates"] == [bar["date"] for bar in bars[-2:]]
    assert (
        datetime.fromisoformat(through) - datetime.fromisoformat(result["dates"][0])
    ).days > 1
    for field, params in (("before", {}), ("after", settings)):
        bt = analyze(bars, rule, 15, params=params)["backtest"]
        values = [p["value"] for p in bt["equity"]]
        actual = result[field]
        assert actual["return_pct"] == pytest.approx(
            (values[-1] / values[-3] - 1) * 100, abs=1e-6
        )
        assert (
            actual["trades"]
            == bt["trades"]
            - analyze(bars[:-2], rule, 15, params=params)["backtest"]["trades"]
        )


@pytest.mark.parametrize("index", [-1, -2, -3])
def test_missing_pricing_or_baseline_session_fails_closed(index):
    bars = _bars([100] * 100)
    del bars[index]
    with pytest.raises(ValueError):
        daily(bars, "trend", 0, {}, {}, "CN", "2026-12-18")


def test_missing_warmup_bad_history_and_unknown_calendar():
    bars = _bars([100] * 90)
    for invalid in (
        bars[-81:],
        bars[:3] + bars[2:],
        [dict(bars[0], date="2026-14-55"), *bars[1:]],
        [dict(bars[0], date="20260101"), *bars[1:]],
        [{}, *bars[1:]],
    ):
        with pytest.raises(ValueError):
            daily(invalid, "trend", 10, {}, {}, "CN", "2026-12-18")
    with pytest.raises(ValueError):
        daily(bars, "trend", 10, {}, {}, "CN", "2029-01-01")
    with pytest.raises(ValueError):
        daily(bars, "trend", -1, {}, {}, "CN", "2026-12-18")
