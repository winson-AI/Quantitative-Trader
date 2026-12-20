"""Offline checks for verified training data and chronological signal screens."""

from copy import deepcopy
from datetime import datetime, timedelta
from math import sqrt
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from quant import intraday, store, twoday
from quant import learning_data as data
from quant import signal_fit as fit

DATES = twoday.sessions("CFFEX", "2026-12-18", 60)
PAIR = DATES[-2:]
NOW = datetime.fromisoformat("2026-12-18T07:00:01+00:00")
CODES = ("IF2612", "IF2703")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("unexpected network request")

    monkeypatch.setattr(httpx, "get", unexpected)
    monkeypatch.setattr(data.alternate_futures, "connect", unexpected)


def day_bars(day, gap=0):
    """Trend up in the morning, down in the afternoon.

    With gap=7 every five-minute entry jumps seven points in the signal's
    direction. The fifth close is still only five points along the trend.
    The gap also prevents breakouts while preserving MA and VWAP alignment.
    """
    bars = []
    for start, sign in (("09:30", 1), ("13:00", -1)):
        opening = datetime.fromisoformat(f"{day} {start}")
        for i in range(120):
            entry = 4000 + sign * (i + (gap if i % 5 == 0 else 0))
            close = 4000 + sign * (i + 1)
            bars.append(
                {
                    "time": (opening + timedelta(minutes=i + 1)).isoformat(" "),
                    "open": entry,
                    "high": max(entry, close),
                    "low": min(entry, close),
                    "close": close,
                    "volume": 10,
                    "oi": 8000,
                }
            )
    return bars


def block(dates, gap=7):
    return [bar for i, day in enumerate(dates) for bar in day_bars(day, gap * (i % 2))]


@pytest.fixture
def feeds(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "test.sqlite3")
    store.init()
    minutes, exchange, daily = {}, {}, {}
    for day, code in zip(PAIR, CODES, strict=True):
        minutes[code] = day_bars(day)
        row = {
            "date": day,
            "open": 4000,
            "high": 4120,
            "low": 3880,
            "price": 3880,
            "volume": 2400,
            "oi": 8000,
        }
        daily[day] = dict(row, provider="新浪", contract=None)
        exchange[day] = {code: dict(row, provider="中金所", contract=code)}
    official = Mock(side_effect=exchange.__getitem__)
    tape = Mock(return_value=daily)
    download = Mock(side_effect=lambda code, now, count, *, through: minutes[code])
    monkeypatch.setattr(data.cffex, "official", official)
    monkeypatch.setattr(data.cffex, "sina_daily", tape)
    monkeypatch.setattr(data.alternate_futures, "fetch_history", download)
    return SimpleNamespace(
        daily=daily,
        exchange=exchange,
        minutes=minutes,
        official=official,
        tape=tape,
        download=download,
    )


def test_history_uses_each_days_contract_and_revalidates_cached_data(feeds):
    result = data.history("IF0", PAIR, NOW)
    assert [r["day"] for r in result] == PAIR
    assert [r["contract"] for r in result] == list(CODES)
    assert [c.args[0] for c in feeds.download.call_args_list] == list(CODES)
    assert all(r["bars"] == feeds.minutes[r["contract"]] for r in result)
    assert data.history("IF0", PAIR, NOW) == result
    assert feeds.official.call_count == feeds.download.call_count == 2
    bad = deepcopy(result[0])
    bad["bars"].pop(50)
    store.write("learning_minutes/IF0", PAIR[0], bad)
    assert data.history("IF0", PAIR, NOW) == result
    assert feeds.download.call_count == 3
    assert feeds.download.call_args.args[0] == CODES[0]
    feeds.daily[PAIR[0]]["price"] += 0.2
    with pytest.raises(ValueError, match="交叉核验"):
        data.history("IF0", PAIR, NOW)
    assert feeds.tape.call_count == 4
    assert feeds.download.call_count == 3


def test_expired_and_recent_contracts_use_historical_windows_without_holdout(feeds):
    dates = twoday.sessions("CFFEX", PAIR[-1], 122)[:-2]
    contracts = ["IF2609"] * 57 + ["IF2612"] * 61 + ["IF2703"] * 2
    feeds.minutes.clear()
    for day, code in zip(dates, contracts, strict=True):
        feeds.minutes.setdefault(code, []).extend(day_bars(day))
        row = dict(feeds.daily[PAIR[0]], date=day)
        feeds.daily[day] = row
        feeds.exchange[day] = {code: dict(row, provider="中金所", contract=code)}
    result = data.history("IF0", dates, NOW)
    assert [r["day"] for r in result] == dates
    assert [r["contract"] for r in result] == contracts
    feeds.tape.assert_called_once_with("IF0", dates)
    assert [
        (call.args[0], call.args[2], call.kwargs["through"])
        for call in feeds.download.call_args_list
    ] == [
        ("IF2609", 57 * 240, dates[56]),
        ("IF2612", 61 * 240, dates[117]),
        ("IF2703", 2 * 240, dates[-1]),
    ]
    assert not any(store.get("learning_minutes/IF0", d) for d in PAIR)
    # Two cache holes separated by a valid day require a three-day span.
    feeds.download.reset_mock()
    for i in (0, 2):
        store.write("learning_minutes/IF0", dates[i], dict(result[i], day=dates[1]))
    feeds.minutes["IF2609"] = feeds.minutes["IF2609"][: 3 * 240]
    assert data.history("IF0", dates, NOW) == result
    feeds.download.assert_called_once_with("IF2609", NOW, 3 * 240, through=dates[2])


@pytest.mark.parametrize(
    "issue", ["absent", "ambiguous", "date", "volume", "oi", "price"]
)
def test_daily_conflicts_stop_before_any_minute_download(feeds, issue):
    day = PAIR[-1]
    if issue == "absent":
        del feeds.daily[day]
    elif issue == "ambiguous":
        row = feeds.exchange[day][CODES[-1]]
        feeds.exchange[day][CODES[0]] = dict(row, contract=CODES[0])
    elif issue == "date":
        feeds.daily[day]["date"] = PAIR[0]
    else:
        feeds.daily[day][issue] += 1
    with pytest.raises(ValueError, match="交叉核验"):
        data.history("IF0", PAIR, NOW)
    feeds.download.assert_not_called()


def conflict(feeds, kind):
    """Sina explicitly identifies a month, but its snapshot is not the final bar."""
    day, code = PAIR[-1], CODES[0]
    bars = feeds.minutes[code] = day_bars(day)
    daily = feeds.daily[day]
    official = dict(daily, provider="中金所", contract=code)
    feeds.exchange[day] = {code: official}
    if kind == "expiry_oi":
        official.update(oi=0, expiry=day)
        bars[-1]["oi"] = 0
        daily["oi"] = 8003
    else:
        # Both daily extrema have occurred before the incomplete 14:37 minute.
        bars[180]["low"] = 3880
        daily.update(volume=2165, price=3903.4, oi=8001)
    dated = dict(daily, contract=code)
    feeds.tape.side_effect = lambda symbol, dates: {
        day: {"IF0": daily, code: dated}[symbol]
    }
    return day, official, dated, bars


@pytest.mark.parametrize("kind", ["expiry_oi", "partial_daily"])
def test_conflicting_snapshot_only_identifies_month_and_never_supplies_prices(
    feeds, kind
):
    day, official, dated, bars = conflict(feeds, kind)
    (row,) = data.history("IF0", [day], NOW)
    assert row["bars"] == bars
    proof = row["arbitration"]
    assert proof["kind"] == kind
    assert proof["continuous"] == feeds.daily[day]
    assert proof["dated"] == dated
    assert proof["exchange"] == official
    assert proof["minuteSource"] == "天勤"
    assert proof["matchedMinute"] == bars[-1 if kind == "expiry_oi" else 216]["time"]
    assert store.get("learning_minutes/IF0", day) == row
    assert data.history("IF0", [day], NOW) == [row]
    feeds.download.assert_called_once()
    dated["price"] += 0.2
    with pytest.raises(ValueError):
        data.history("IF0", [day], NOW)


@pytest.mark.parametrize("issue", ["no_expiry", "nonzero", "bad_oi", "final_oi"])
def test_expiry_requires_official_delivery_and_plausible_final_lots(feeds, issue):
    day, official, dated, bars = conflict(feeds, "expiry_oi")
    if issue == "no_expiry":
        del official["expiry"]
    elif issue == "nonzero":
        official["oi"] = bars[-1]["oi"] = 1
    elif issue == "bad_oi":
        dated["oi"] = feeds.daily[day]["oi"] = 8011
    else:
        bars[-1]["oi"] = dated["oi"]
    with pytest.raises(ValueError):
        data.history("IF0", [day], NOW)
    assert not store.get("learning_minutes/IF0", day)


def partial_extreme(feeds):
    day, official, dated, bars = conflict(feeds, "partial_daily")
    daily = feeds.daily[day]
    daily["high"] = dated["high"] = official["high"] - 0.4
    snapshots = {"IF0": daily, CODES[0]: dated}
    for i, code in enumerate(("IF2701", "IF2703", "IF2706"), 1):
        ref = dict(official, contract=code, open=4000 + i)
        feeds.exchange[day][code] = ref
        snapshots[code] = dict(ref, provider="新浪", volume=2000)
    feeds.tape.side_effect = lambda symbol, dates: {day: snapshots.get(symbol)}
    return day, snapshots, bars


def test_partial_extreme_preserves_all_evidence_and_keeps_the_verified_high(feeds):
    day, snapshots, bars = partial_extreme(feeds)
    (row,) = data.history("IF0", [day], NOW)
    proof = row["arbitration"]
    assert proof["kind"] == "partial_extreme"
    assert proof["months"] == {
        code: quote for code, quote in snapshots.items() if code != "IF0"
    }
    assert proof["continuous"]["high"] == proof["dated"]["high"] == 4119.6
    assert proof["exchange"]["high"] == max(r["high"] for r in row["bars"]) == 4120
    assert proof["matchedMinute"] == bars[216]["time"]
    assert row["bars"] == bars


@pytest.mark.parametrize(
    "issue",
    [
        "missing_month",
        "missing_snapshot",
        "ambiguous",
        "other_day",
        "two_extremes",
        "bad_oi",
        "bad_high",
        "stale_full_volume",
    ],
)
def test_partial_extreme_requires_unique_complete_month_mapping_and_exact_full_day(
    feeds, issue
):
    day, snapshots, bars = partial_extreme(feeds)
    if issue == "missing_month":
        del feeds.exchange[day]["IF2703"]
    elif issue == "missing_snapshot":
        del snapshots["IF2706"]
    elif issue == "ambiguous":
        feeds.exchange[day]["IF2701"]["open"] = 4000
        snapshots["IF2701"] = dict(snapshots["IF0"], contract="IF2701")
    elif issue == "other_day":
        snapshots["IF2706"]["date"] = PAIR[0]
    elif issue == "two_extremes":
        snapshots["IF0"]["low"] = snapshots[CODES[0]]["low"] = 3880.2
    elif issue == "bad_oi":
        bars[216]["oi"] = 8007
    elif issue == "bad_high":
        bars[0]["high"] = 4120.2
    else:
        snapshots["IF2703"]["volume"] = 2400
    with pytest.raises(ValueError):
        data.history("IF0", [day], NOW)
    assert not store.get("learning_minutes/IF0", day)


@pytest.mark.parametrize(
    "issue",
    [
        "ambiguous",
        "wrong_month",
        "price",
        "before_oi",
        "after_oi",
        "volume",
        "low",
        "terminal",
    ],
)
def test_partial_day_must_agree_with_both_sides_of_a_real_minute_and_full_day(
    feeds, issue
):
    day, official, dated, bars = conflict(feeds, "partial_daily")
    if issue == "ambiguous":
        feeds.exchange[day][CODES[-1]] = dict(official, contract=CODES[-1])
    elif issue == "wrong_month":
        dated["contract"] = CODES[-1]
    elif issue == "price":
        dated["price"] = feeds.daily[day]["price"] = 3904.2
    elif issue == "before_oi":
        bars[215]["oi"] = 7995
    elif issue == "after_oi":
        bars[216]["oi"] = 8007
    elif issue == "volume":
        dated["volume"] = feeds.daily[day]["volume"] = 2160
    elif issue == "low":
        bars[180]["low"] = bars[180]["close"]
    else:
        bars[-1]["volume"] += 1
    with pytest.raises(ValueError):
        data.history("IF0", [day], NOW)
    assert not store.get("learning_minutes/IF0", day)


@pytest.mark.parametrize(
    "issue", ["gap", "duplicate", "volume", "oi", "high", "invalid_ohlc"]
)
def test_bad_minutes_never_enter_cache(feeds, issue):
    bars = feeds.minutes[CODES[0]]
    if issue == "gap":
        bars.pop(75)
    elif issue == "duplicate":
        bars[75] = bars[74]
    elif issue == "invalid_ohlc":
        bars[75]["low"] = bars[75]["close"] + 1
    elif issue == "high":
        bars[75]["high"] = 4500
    else:
        bars[-1][issue] += 1
    with pytest.raises(ValueError):
        data.history("IF0", PAIR, NOW)
    assert not store.get("learning_minutes/IF0", PAIR[0])


def test_history_requires_consecutive_completed_trading_days(feeds):
    for dates, now in [
        ([], NOW),
        ([DATES[-3], DATES[-1]], NOW),
        (PAIR[::-1], NOW),
        (PAIR, NOW - timedelta(seconds=2)),
    ]:
        with pytest.raises(ValueError):
            data.history("IF0", dates, now)
    feeds.tape.assert_not_called()


def report_for(bars):
    return {
        "symbol": "IF0",
        "dates": PAIR,
        "through": PAIR[-1],
        "cost": 1.0,
        "replay": intraday.replay(bars, 1.0),
        "validation": [
            {
                "day": day,
                "contract": code,
                "selected": "天勤",
                "sources": ["中金所", "天勤"],
                "close": 3880,
                "volume": 2400,
                "oi": 8000,
            }
            for day, code in zip(PAIR, CODES, strict=True)
        ],
    }


def test_holdout_requires_independent_confirmations_and_exact_replay():
    bars = block(PAIR)
    report = report_for(bars)
    data.verify_pair(report, bars, NOW)
    for change in [
        {"sources": ["天勤", "天勤"]},
        {"selected": "新浪"},
        {"contract": "IC2612"},
        {"contract": "IF0"},
        {"close": 3880.2},
        {"volume": 2399},
        {"oi": 8001},
        {"day": PAIR[1]},
    ]:
        bad = deepcopy(report)
        bad["validation"][0].update(change)
        with pytest.raises(ValueError):
            data.verify_pair(bad, bars, NOW)
    with pytest.raises(ValueError):
        data.verify_pair(report, bars[:-1], NOW)
    with pytest.raises(ValueError):
        data.verify_pair(report, bars, NOW - timedelta(seconds=2))
    with pytest.raises(ValueError):
        data.verify_pair(dict(report, cost=1.2), bars, NOW)
    # Change an entry but preserve day OHLC, volume and final open interest.
    bars[20]["open"] += 1
    with pytest.raises(ValueError, match="复现"):
        data.verify_pair(report, bars, NOW)


def assert_replay(stats, replay):
    for key in ("samples", "wins", "net"):
        assert stats[key] == replay[key]
    for side in ("long", "short"):
        for key in ("samples", "wins", "net"):
            assert stats[side][key] == replay[side][key]


@pytest.mark.parametrize("cost", [0, 0.6, 1.25, 5.0])
def test_original_replay_grid_entry_exit_lunch_volume_and_cost(cost):
    bars = block(PAIR)
    bars[25]["volume"] = 0  # Missing first print of window 2.
    bars[39]["volume"] = 0  # Missing final print of window 4 and next signal.
    rows = fit.outcomes(bars, cost)
    stats = fit.stats(rows)
    assert_replay(stats, intraday.replay(bars, cost))
    assert len(rows) == 77
    assert [r["time"][11:16] for r in rows[:3]] == ["09:50", "10:00", "10:15"]
    assert (rows[0]["entry"], rows[0]["exit"]) == (4020, 4025)
    assert (rows[-1]["entry"], rows[-1]["exit"]) == (3878, 3880)
    assert rows[-1]["side"] == "short"
    assert rows[-1]["gross"] == -2
    assert rows[-1]["net"] == -2 - cost
    assert stats["gross"] == 37 * 5 - 40 * 2
    assert stats["net"] == pytest.approx(stats["gross"] - cost * 77)
    assert stats["stress"] == pytest.approx(stats["net"] - 0.4 * 77)
    assert stats["correct"] == 37 and stats["wrong"] == 40
    assert stats["wins"] == (37 if cost < 5 else 0)
    assert stats["drawdown"] == pytest.approx((2 + cost) * 40)
    assert {r["time"][11:16] for r in rows if r["side"] == "short"} == {
        f"{m // 60:02d}:{m % 60:02d}" for m in range(13 * 60 + 20, 15 * 60, 5)
    }


@pytest.mark.parametrize("cost", [-0.1, True, float("inf"), float("nan")])
def test_outcomes_rejects_invalid_cost_as_original_replay_does(cost):
    with pytest.raises(ValueError):
        fit.outcomes(day_bars(PAIR[0]), cost)


def test_cost_is_subtracted_before_rounding_even_at_a_net_win_boundary():
    bars = day_bars(PAIR[0])[:25]
    bars[20]["open"] = 4020.2
    cost = 4.799999995
    replay = intraday.replay(bars, cost)
    assert replay["samples"] == replay["wins"] == 1
    assert_replay(fit.stats(fit.outcomes(bars, cost)), replay)


def test_signal_uses_only_the_closed_prefix():
    bars = day_bars(PAIR[-1])
    original = fit.outcomes(bars, 1)[0]
    modified = fit.outcomes(bars[:20] + day_bars(PAIR[-1], 7)[20:], 1)[0]
    assert original["signal"] == modified["signal"]
    assert (original["net"], modified["net"]) == (4, -3)


@pytest.mark.parametrize("sign,side", [(1, "long"), (-1, "short")])
def test_confirmation_requires_same_direction(sign, side):
    signal = {
        "side": side,
        "score": 60 * sign,
        "factors": [{"points": sign * p} for p in (30, 20, 25, -15, 0)],
    }
    assert fit.matches("break", signal)
    for key in ("volume", "break_volume", "supported", "confirmed", "range"):
        assert not fit.matches(key, signal)
    assert not fit.matches("strong60", dict(signal, side="flat"))


@pytest.fixture(scope="module")
def trained():
    training = block(DATES[:46])
    return fit.select(training, DATES[:46], 1)


def test_selection_counts_idle_days_and_uses_training_only(trained):
    stage = trained["train"]
    assert (stage["start"], stage["end"], stage["days"]) == (DATES[0], DATES[45], 46)
    assert stage["before"]["samples"] == 46 * 40
    assert stage["after"]["samples"] == 23 * 40
    # 23 days make 40 * (5 - 1 - 0.4) = 144 each. The other 23 are idle.
    expected = 72 - 72 / sqrt(45)
    assert trained["scores"][trained["rule"]] == pytest.approx(expected)
    assert trained["scores"]["moderate"] < 0


def test_validation_is_one_frozen_attempt_without_reselection(trained, monkeypatch):
    frozen = deepcopy(trained)
    monkeypatch.setattr(fit, "select", lambda *a, **kw: pytest.fail("refit"))
    check, test = block(DATES[46:-2]), block(PAIR)
    passed = fit.validate(frozen, check, test, DATES, 1)
    assert passed["accepted"] and not passed["reasons"]
    assert passed["check"]["days"] == 12
    assert passed["test"]["days"] == 2
    assert_replay(passed["check"]["before"], intraday.replay(check, 1))
    assert_replay(passed["test"]["before"], intraday.replay(test, 1))
    assert passed["breakdown"]["long"]["am"]["samples"] == 40
    assert passed["breakdown"]["long"]["pm"]["samples"] == 0
    assert passed["breakdown"]["short"]["worst"]["net"] == -3
    # Every holdout signal now belongs to the losing training subgroup.
    changed = [bar for d in PAIR for bar in day_bars(d, 7)]
    failed = fit.validate(frozen, check, changed, DATES, 1)
    assert not failed["accepted"] and failed["reasons"]
    assert failed["test"]["after"]["samples"] == 0
    assert failed["check"] == passed["check"]
    for field in ("rule", "train", "scores"):
        assert failed[field] == passed[field] == trained[field]
    assert frozen == trained


def test_selection_and_validation_reject_incomplete_or_shifted_days(trained):
    training = block(DATES[:46])
    check, test = block(DATES[46:-2]), block(PAIR)
    with pytest.raises(ValueError):
        fit.select(training[1:], DATES[:46], 1)
    with pytest.raises(ValueError):
        fit.select(training, DATES[1:47], 1)
    hole = DATES[:20] + DATES[21:47]
    with pytest.raises(ValueError):
        fit.select(block(hole), hole, 1)
    with pytest.raises(ValueError):
        fit.validate(trained, check[1:], test, DATES, 1)
    with pytest.raises(ValueError):
        fit.validate(trained, check, test[:-1], DATES, 1)
    with pytest.raises(ValueError):
        fit.validate(trained, check, block(DATES[-3:-1]), DATES, 1)
    # Preserve count and day starts but replace a minute with its neighbour.
    check[77] = check[78]
    with pytest.raises(ValueError):
        fit.validate(trained, check, test, DATES, 1)


def test_recurring_weakness_requires_losses_in_all_three_blocks():
    # Strong windows net +4. Weak windows net -5, so both directions lose
    # overall in training and validation before applying the screen.
    frozen = fit.select(block(DATES[:46], 9), DATES[:46], 1)
    check = block(DATES[46:-2], 9)
    test = block(PAIR, 9)
    result = fit.validate(frozen, check, test, DATES, 1)
    assert result["blocked"] == ["long", "short"]
    # Only the holdout long side recovers. A block must never invert trades.
    test[240:360] = day_bars(PAIR[1])[:120]
    recovered = fit.validate(frozen, check, test, DATES, 1)
    assert recovered["blocked"] == ["short"]
    assert_replay(recovered["test"]["before"], intraday.replay(test, 1))
    assert recovered["test"]["after"]["long"]["samples"] == 40
    assert recovered["test"]["after"]["short"]["samples"] == 20


def test_zero_stressed_return_cannot_pass_despite_positive_net():
    cost = 4.6
    frozen = fit.select(block(DATES[:46]), DATES[:46], cost)
    result = fit.validate(frozen, block(DATES[46:-2]), block(PAIR), DATES, cost)
    assert not result["accepted"]
    for key in ("train", "check", "test"):
        stage = result[key]["after"]
        assert stage["net"] > 0 and stage["stress"] == 0
    assert len(result["reasons"]) == 3


def test_one_sided_training_cannot_qualify_a_screen():
    training = block(DATES[:46])
    for row in training:
        if row["time"][11:13] >= "13":
            row["volume"] = 0
    with pytest.raises(ValueError, match="信号不足"):
        fit.select(training, DATES[:46], 1)
