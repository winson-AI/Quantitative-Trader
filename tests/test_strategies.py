"""Deterministic prices with deliberately large gaps to expose timing errors."""

import json
from datetime import date, timedelta
from math import exp, sin, sqrt
from statistics import fmean, stdev
from unittest import TestCase

from quant.strategies import STRATEGIES, analyze


def make_bars(prices):
    return [
        {
            "date": (date(2025, 1, 1) + timedelta(days=i)).isoformat(),
            "open": p,
            "high": p,
            "low": p,
            "close": p,
            "volume": 0,
        }
        for i, p in enumerate(prices)
    ]


class StrategyTests(TestCase):
    def test_constant_nav_no_signals_or_nan(self):
        for strategy in STRATEGIES:
            with self.subTest(strategy=strategy):
                result = analyze(make_bars([1.0145] * 120), strategy)
                self.assertEqual(result["signal"], "neutral")
                self.assertEqual(result["indicators"]["rsi14"], 50)
                self.assertEqual(result["indicators"]["volatility"], 0)
                test = result["backtest"]
                self.assertEqual(test["return_pct"], 0)
                self.assertEqual(test["drawdown_pct"], 0)
                self.assertEqual(test["trades"], 0)
                self.assertIsNone(test["sharpe"])
                json.dumps(result, allow_nan=False)

    def test_trend_exact_decay_and_volatility_filter(self):
        result = analyze(make_bars([100] * 80 + [101]))
        self.assertEqual(result["signal"], "bullish")
        self.assertEqual(result["backtest"]["trades"], 0)
        for tau in (20, 80):
            self.assertAlmostEqual(
                result["indicators"][f"ewma{tau}"], 101 - exp(-1 / tau)
            )
        # Large shock lifts the fast line but the annualized risk blocks entry.
        result = analyze(make_bars([100] * 80 + [120]))
        self.assertAlmostEqual(result["indicators"]["volatility"], 20 * sqrt(252 / 20))
        self.assertEqual(result["signal"], "neutral")
        falling = analyze(make_bars(list(range(180, 80, -1))))
        self.assertEqual(falling["signal"], "bearish")
        self.assertEqual(falling["indicators"]["rsi14"], 0)
        self.assertEqual(falling["backtest"]["trades"], 0)

    def test_breakout_compares_with_prior_high_not_current_bar(self):
        bars = make_bars([100] * 80 + [110])
        bars[-2]["high"] = 110
        bars[-1]["high"] = 112
        self.assertEqual(analyze(bars, "breakout")["signal"], "neutral")
        bars[-2]["high"] = 109
        signal = analyze(bars, "breakout")
        self.assertEqual(signal["signal"], "bullish")
        self.assertEqual(signal["indicators"]["high20"], 109)
        self.assertEqual(signal["backtest"]["trades"], 0)

    def test_breakout_carries_state_and_exits_after_confirmed_close(self):
        bars = make_bars([100] * 80 + [105, 102, 100, 99, 97])
        self.assertEqual(analyze(bars[:-2], "breakout")["signal"], "bullish")
        self.assertEqual(analyze(bars[:-1], "breakout")["signal"], "bearish")
        self.assertEqual(analyze(bars[:-1], "breakout")["backtest"]["trades"], 1)
        self.assertEqual(analyze(bars, "breakout")["backtest"]["trades"], 2)

    def test_fill_at_next_open_both_fees_and_overnight_gap(self):
        bars = make_bars([100] * 80 + [105, 132, 90, 110])
        bars[-3].update(open=120, low=120)
        bars[-1].update(open=80, low=80)
        bt = analyze(bars, "breakout", fee_bps=100)["backtest"]
        curve = bt["equity"]
        self.assertEqual(bt["start"], bars[79]["date"])
        self.assertEqual(bt["end"], bars[-1]["date"])
        self.assertEqual(curve[0]["value"], 1)
        self.assertEqual(curve[1]["value"], 1)  # close signal, no same-day fill
        self.assertAlmostEqual(curve[2]["value"], 132 / (120 * 1.01))
        self.assertAlmostEqual(curve[3]["value"], 90 / (120 * 1.01))
        self.assertAlmostEqual(curve[4]["value"], 80 * 0.99 / (120 * 1.01))
        self.assertAlmostEqual(
            bt["drawdown_pct"], (80 * 0.99 / 132 - 1) * 100, places=4
        )
        self.assertAlmostEqual(bt["benchmark_pct"], (110 / 105 - 1) * 100, places=4)
        self.assertEqual(bt["trades"], 2)

    def test_reversion_requires_recovery_and_exits_at_mean_or_new_low(self):
        prices = [100] * 80 + [80, 95, 96]
        self.assertEqual(
            analyze(make_bars(prices[:-2]), "reversion")["signal"], "bearish"
        )
        recovered = analyze(make_bars(prices[:-1]), "reversion")
        self.assertEqual(recovered["signal"], "bullish")
        self.assertEqual(recovered["backtest"]["trades"], 0)
        held = analyze(make_bars(prices), "reversion", fee_bps=0)
        self.assertEqual(held["signal"], "bullish")
        self.assertEqual(held["backtest"]["trades"], 1)
        self.assertEqual(held["backtest"]["return_pct"], 0)  # bought at next NAV
        self.assertEqual(
            analyze(make_bars(prices + [100]), "reversion")["signal"], "neutral"
        )
        self.assertEqual(
            analyze(make_bars(prices + [70]), "reversion")["signal"], "bearish"
        )

    def test_future_bars_cannot_change_past_equity_and_signal_sets_next_exposure(self):
        bars = make_bars([100 + 7 * sin(i / 5) + i / 30 for i in range(160)])
        for bar in bars:
            bar.update(open=bar["close"] * 0.99, low=bar["close"] * 0.99)
        for strategy in STRATEGIES:
            full = analyze(bars, strategy, 0)["backtest"]["equity"]
            for stop in (81, 92, 137, 159):
                partial = analyze(bars[:stop], strategy, 0)
                curve = partial["backtest"]["equity"]
                self.assertEqual(curve, full[: len(curve)])
                # Moving only the next close cannot change the position at its open.
                changed = bars[:stop] + [dict(bars[stop], close=200, high=200)]
                next_value = analyze(changed, strategy, 0)["backtest"]["equity"][-1][
                    "value"
                ]
                ratio = next_value / full[len(curve)]["value"]
                expected = (
                    200 / bars[stop]["close"] if partial["signal"] == "bullish" else 1
                )
                self.assertAlmostEqual(ratio, expected)

    def test_annualized_sharpe_and_no_forced_exit(self):
        bars = make_bars(list(range(100, 225)))
        test = analyze(bars, "trend", fee_bps=0)["backtest"]
        self.assertEqual(test["trades"], 1)
        self.assertEqual(test["return_pct"], test["benchmark_pct"])
        daily = [0] + [1 / p for p in range(180, 224)]
        expected = fmean(daily) / stdev(daily) * sqrt(252)
        self.assertAlmostEqual(test["sharpe"], expected, places=3)

    def test_reject_invalid_prices_dates_parameters_and_short_history(self):
        bars = make_bars([100.0] * 81)
        for patch in (
            {"date": bars[-2]["date"]},
            {"open": 0},
            {"close": float("nan")},
            {"high": 99},
            {"low": 101},
            {"close": None},
        ):
            with self.assertRaises(ValueError):
                analyze(bars[:-1] + [dict(bars[-1], **patch)])
        with self.assertRaises(ValueError):
            analyze(bars[:-1])
        with self.assertRaises(ValueError):
            analyze(bars, "unknown")
        for fee in (-1, float("nan"), 10000):
            with self.assertRaises(ValueError):
                analyze(bars, fee_bps=fee)
