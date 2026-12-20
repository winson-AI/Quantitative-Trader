from datetime import date, timedelta
from math import sin

import pytest

from quant.model import model_review
from quant.strategies import STRATEGIES, analyze


def series(prices):
    return [
        {
            "open": x,
            "high": x,
            "low": x,
            "close": x,
            "date": (date(2025, 1, 1) + timedelta(days=i)).isoformat(),
        }
        for i, x in enumerate(prices)
    ]


def test_model_needs_history_and_handles_flat_input():
    flat = series([3.4] * 220)
    assert model_review(flat[:180]) is None
    m = model_review(flat)
    assert m["samples"] == 199
    assert m["baseline"] == m["accuracy"] == 100
    assert m["score"] < 50
    assert m["test_start"] == flat[-60]["date"]


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_fixed_latest_signal_regardless_of_backtest_window(strategy):
    bars = series(
        [
            165 if i < 360 else 100 + 0.05 * (i - 360) + 0.25 * sin(i / 3)
            for i in range(500)
        ]
    )
    full = analyze(bars, strategy)
    short = analyze(bars, strategy, days=30)
    for key in ("signal", "reason", "condition", "indicators"):
        assert full[key] == short[key]
    assert len(short["backtest"]["equity"]) == 31
    assert short["backtest"]["start"] == bars[-31]["date"]
