from math import exp, sin
from statistics import fmean, pstdev

import pytest

from quant.strategies import PARAMS, STRATEGIES, analyze, normalize_params
from tests.test_strategies import make_bars


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_defaults_preserve_full_output_and_schema(strategy):
    bars = make_bars([100 + 7 * sin(i / 5) + i / 30 for i in range(160)])
    defaults = {key: field["default"] for key, field in PARAMS[strategy].items()}
    assert normalize_params(strategy) == defaults
    assert analyze(bars, strategy) == analyze(bars, strategy, params=defaults)
    assert "risk_exits" not in analyze(bars, strategy)["backtest"]
    for key, field in PARAMS[strategy].items():
        assert set(field) == {"label", "unit", "min", "max", "default", "step"}
        assert field["step"] == (1 if field["unit"] == "日" else 0.1)
        assert field["min"] <= field["default"] <= field["max"]
        if key in ("stop_loss", "take_profit", "max_hold"):
            assert field["default"] == 0


@pytest.mark.parametrize(
    "bad",
    [
        "10",
        None,
        True,
        False,
        [],
        {},
        float("nan"),
        float("inf"),
        -1,
        100.1,
        9.09,
        0.01,
        10**500,
    ],
)
def test_reject_invalid_values(bad):
    with pytest.raises(ValueError):
        normalize_params("breakout", {"stop_loss": bad})


@pytest.mark.parametrize(
    ("rule", "params"),
    [
        ("unknown", {}),
        ("trend", []),
        ("trend", {"__class__": 5}),
        ("trend", {"fast_days": 12.1}),
        ("trend", {"fast_days": 15, "slow_days": 15}),
        ("trend", {"slow_days": 10}),
        ("trend", {"slow_days": 81}),
        ("breakout", {"entry_days": 80}),
        ("breakout", {"exit_days": 0}),
        ("breakout", {"max_hold": 1.5}),
        ("reversion", {"period": 80}),
        ("reversion", {"deviations": 5.1}),
        ("reversion", {"vol_cap": 3}),
    ],
)
def test_reject_invalid_fields_and_periods(rule, params):
    with pytest.raises(ValueError):
        normalize_params(rule, params)


def test_decimal_fields_and_days_canonicalized_without_mutating_input():
    user = {"period": 8.0, "deviations": 1, "stop_loss": 2.3}
    config = normalize_params("reversion", user)
    assert type(config["period"]) is int
    assert type(config["deviations"]) is float
    assert config["stop_loss"] == 2.3
    assert set(user) == {"period", "deviations", "stop_loss"}
    config["period"] = 50
    assert normalize_params("reversion")["period"] == 20


def test_custom_trend_decay_and_cap():
    bars = make_bars([100] * 80 + [120])
    settings = {"fast_days": 3, "slow_days": 15, "vol_cap": 80.1}
    result = analyze(bars, params=settings)
    assert result["signal"] == "bullish"
    for tau in (3, 15):
        assert result["indicators"][f"ewma{tau}"] == pytest.approx(
            120 - 20 * exp(-1 / tau)
        )
    assert "80.1%" in result["condition"]
    assert analyze(bars)["signal"] == "neutral"


def test_shorter_channels_use_configured_periods_and_exclude_current_bar():
    bars = make_bars([100] * 80 + [105, 104])
    bars[70]["high"] = 110
    settings = {"entry_days": 4, "exit_days": 1}
    active = analyze(bars[:-1], "breakout", params=settings)
    assert active["signal"] == "bullish"
    assert active["indicators"]["high4"] == 100
    assert "4 日" in active["reason"]
    assert analyze(bars[:-1], "breakout")["signal"] == "neutral"
    closed = analyze(bars, "breakout", params=settings)
    assert closed["signal"] == "bearish"
    assert closed["indicators"]["low1"] == 105
    assert closed["backtest"]["trades"] == 1


def test_custom_reversion_window_and_deviations():
    prices = [100] * 80 + [80, 88]
    bars = make_bars(prices)
    result = analyze(bars, "reversion", params={"period": 5, "deviations": 1})
    mean = fmean(prices[-5:])
    assert result["indicators"]["ma5"] == mean
    assert result["indicators"]["lower_band"] == pytest.approx(
        mean - pstdev(prices[-5:])
    )
    assert result["signal"] == "bullish"
    assert "5 日" in result["reason"]
    assert analyze(bars, "reversion")["signal"] == "bearish"


def test_stop_uses_actual_entry_open_and_exits_on_next_open_despite_gap():
    bars = make_bars([100] * 80 + [105, 104.5, 115, 117])
    bars[81].update(open=110, high=110)
    bars[82].update(open=96, low=96)
    settings = {"stop_loss": 5}
    triggered = analyze(bars[:82], "breakout", 0, params=settings)
    assert triggered["signal"] == "bearish"
    assert "止损 5%" in triggered["reason"]
    assert "下一交易日开盘" in triggered["condition"]
    bt = triggered["backtest"]
    assert bt["return_pct"] == -5 and bt["trades"] == 1
    assert bt["risk_exits"] == [
        {
            "date": bars[81]["date"],
            "rule": "stop_loss",
            "entry_date": bars[81]["date"],
            "entry_open": 110,
            "close": 104.5,
            "held_days": 1,
            "change_pct": -5,
            "execute_date": None,
        }
    ]
    complete = analyze(bars, "breakout", 0, params=settings)
    bt = complete["backtest"]
    assert bt["equity"][:3] == triggered["backtest"]["equity"]
    assert bt["equity"][-1]["value"] == pytest.approx(96 / 110)
    assert bt["risk_exits"][0]["execute_date"] == bars[82]["date"]
    assert bt["trades"] == 2
    assert complete["signal"] == "neutral"
    assert "保持空仓" in complete["condition"]


def test_profit_is_close_only_and_same_run_cannot_reenter():
    bars = make_bars([100] * 80 + [105, 110, 121, 122, 125, 75, 145, 146])
    bars[81].update(low=80, high=140)  # both intraday thresholds crossed
    settings = {"stop_loss": 5, "take_profit": 10}

    def run(length):
        return analyze(bars[:length], "breakout", 0, params=settings)

    assert run(82)["backtest"]["risk_exits"] == []
    assert run(82)["signal"] == "bullish"
    assert "止盈 10%" in run(83)["reason"]
    assert run(83)["signal"] == "neutral"
    assert run(84)["backtest"]["risk_exits"][0]["rule"] == "take_profit"
    assert run(85)["backtest"]["trades"] == 2
    assert run(86)["signal"] == "bearish"
    assert run(87)["signal"] == "bullish"
    assert run(88)["backtest"]["trades"] == 3


def test_holding_limit_counts_entry_session_and_survives_window_change():
    bars = make_bars([100] * 80 + [110, 111, 112, 113, 114, 115, 116])
    params = {"max_hold": 3}
    result = analyze(bars[:84], "breakout", params=params)
    event = result["backtest"]["risk_exits"][0]
    assert event["rule"] == "max_hold"
    assert event["date"] == bars[83]["date"]
    assert event["entry_date"] == bars[81]["date"]
    assert event["held_days"] == 3
    assert "最长持仓 3 日" in result["reason"]
    narrow = analyze(bars[:84], "breakout", days=1, params=params)
    assert narrow["backtest"]["risk_exits"] == [event]
    later = analyze(bars, "breakout", days=2, params=params)
    full = analyze(bars, "breakout", params=params)
    assert later["backtest"]["risk_exits"] == []
    assert later["backtest"]["trades"] == 0
    for field in ("signal", "reason", "condition", "indicators"):
        assert later[field] == full[field]


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_single_session_limit_and_prefix_invariance(strategy):
    # All three strategies have an entry signal at the penultimate close.
    prices = [100] * 80 + ([80, 95, 96] if strategy == "reversion" else [101, 102, 103])
    bars = make_bars(prices)
    params = {"max_hold": 1}
    full = analyze(bars, strategy, params=params)
    events = full["backtest"]["risk_exits"]
    assert events and all(e["held_days"] == 1 for e in events)
    partial = analyze(bars[:-1], strategy, params=params)
    assert partial["backtest"]["equity"] == full["backtest"]["equity"][:-1]
