from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from quant.checkpoints import advance, crossings, expire


def quote(clock, price=4010.2, day="2026-12-21"):
    return {"time": f"{day} {clock}", "price": price}


def test_threshold_direction_touch_and_gap():
    levels = [
        {"price": 4005, "direction": "both", "name": "中线"},
        {"price": 4006, "direction": "up", "name": "突破"},
        {"price": 4002, "direction": "down", "name": "下破"},
    ]
    original = deepcopy(levels)
    assert crossings(4000, 4006, levels) == [
        {**levels[0], "direction": "up"},
        levels[1],
    ]
    assert crossings(4010, 4000, levels) == [
        {**levels[0], "direction": "down"},
        levels[2],
    ]
    assert not crossings(4000, 4004, levels)
    assert not crossings(4005, 4005, levels)
    assert not crossings(4005, 4004, levels)
    assert not crossings(4006, 4010, levels)
    assert levels == original


def test_freeze_original_side_price_and_cost_and_reject_replays():
    initial = {}
    first = advance(initial, quote("09:30:15"), "long", 0.6)
    assert initial == {}
    assert first["pending"] == {
        "time": "2026-12-21 09:30:15",
        "due": "2026-12-21 09:35:15",
        "side": "long",
        "price": 4010.2,
        "cost": 0.6,
    }
    before = advance(first, quote("09:35:14", 3800), "short", 30)
    assert before["pending"] == first["pending"]
    assert before["samples"] == 0
    saved = deepcopy(before)
    settled = advance(before, quote("09:35:15", 4011), "short", 0.2)
    assert before == saved
    assert settled["long"] == {"samples": 1, "wins": 1, "net": 0.2}
    assert settled["recent"] == [
        {
            **first["pending"],
            "end": "2026-12-21 09:35:15",
            "exit": 4011,
            "net": 0.2,
        }
    ]
    assert settled["pending"]["side"] == "short"
    assert settled["pending"]["time"] == settled["recent"][0]["end"]
    assert settled["pending"]["price"] == 4011
    assert settled["pending"]["cost"] == 0.2
    for replay in ("09:35:15", "09:30:14"):
        assert advance(settled, quote(replay, 3800), "long", 0) == settled
    after = advance(settled, quote("09:40:45", 4012.4), "flat", 0)
    assert after["pending"] is None
    assert after["short"] == {"samples": 1, "wins": 0, "net": -1.6}
    assert after["samples"] == 2 and after["wins"] == 1
    assert after["net"] == -1.4
    assert [x["side"] for x in after["recent"]] == ["short", "long"]
    assert advance(after, quote("09:40:45", 3920), "short", 0) == after


def test_flat_and_exact_break_even_are_not_wins():
    book = advance({}, quote("13:00:00"), "flat", 0.1)
    assert book["pending"] is None
    assert advance(book, quote("13:00:00"), "long", 0.1) == book
    book = advance(book, quote("13:00:01"), "short", 0.2)
    book = advance(book, quote("13:05:01", 4010.0), "flat", 0)
    assert book["samples"] == 1 and book["wins"] == 0 and book["net"] == 0


def test_late_quote_counts_one_miss_and_can_start_fresh_window():
    pending = advance({}, quote("10:00:00"), "long", 0.5)
    late = advance(pending, quote("10:05:31", 4123), "short", 1)
    assert late["missed"] == 1 and not late["samples"] and not late["recent"]
    assert late["pending"]["time"] == "2026-12-21 10:05:31"
    assert advance(late, quote("10:05:20", 4015), "flat", 0) == late
    settled = advance(late, quote("10:10:32", 4119), "flat", 0)
    assert settled["missed"] == 1 and settled["short"]["net"] == 3


def test_expire_during_outage_converts_timezone_and_never_backfills():
    book = advance({}, quote("10:00:00"), "short", 0.5)
    deadline = datetime.fromisoformat("2026-12-21T02:05:30Z")
    assert expire(book, deadline) == book
    expired = expire(book, deadline + timedelta(microseconds=1))
    assert expired["missed"] == 1 and expired["pending"] is None
    assert expired["samples"] == 0 and expired["net"] == 0
    assert expire(expired, deadline + timedelta(hours=1)) == expired
    assert advance(expired, quote("10:05:30", 3950), "long", 1) == expired
    with pytest.raises(ValueError):
        expire(book, deadline.replace(tzinfo=None))


@pytest.mark.parametrize(
    "start,end", [("11:25:00", "11:30:00"), ("14:55:00", "15:00:00")]
)
def test_expiry_exactly_at_session_boundary(start, end):
    book = advance({}, quote(start), "long", 0.2)
    assert book["pending"]["due"].endswith(end)
    result = advance(book, quote(end, 4012), "short", 0.2)
    assert result["samples"] == 1 and result["net"] == 1.6
    assert result["pending"] is None


@pytest.mark.parametrize(
    "clock",
    [
        "09:29:59",
        "11:25:01",
        "11:30:00",
        "12:30:00",
        "14:55:01",
        "15:00:00",
        "21:30:00",
    ],
)
def test_must_have_a_full_five_minutes_in_one_session(clock):
    assert advance({}, quote(clock), "short", 0.2)["pending"] is None


def test_lunch_quote_does_not_settle_morning_position():
    book = advance({}, quote("11:25:00"), "long", 0.2)
    ignored = advance(book, quote("11:30:02", 4050), "short", 0.2)
    assert ignored["samples"] == 0
    resumed = advance(ignored, quote("13:00:00", 4000), "short", 0.2)
    assert resumed["missed"] == 1 and resumed["samples"] == 0
    assert resumed["pending"]["side"] == "short"


def test_recent_is_capped_but_cumulative_totals_are_not():
    book = {}
    for day in (21, 22):
        start = datetime(2026, 12, day, 9, 30)
        for i in range(25):
            stamp = (start + timedelta(minutes=5 * i)).isoformat(" ")
            book = advance(book, {"time": stamp, "price": 4100 - i}, "short", 0.8)
    assert book["samples"] == book["wins"] == 48
    assert book["net"] == 9.6 and not book["missed"]
    assert len(book["recent"]) == 30
    ends = [r["end"] for r in book["recent"]]
    assert ends == sorted(ends, reverse=True)
    assert ends[0] == "2026-12-22 11:30:00"


@pytest.mark.parametrize(
    "price,cost,side",
    [
        (0, 0, "short"),
        (float("nan"), 0, "long"),
        (1, -1, "long"),
        (1, float("inf"), "flat"),
        (1, 0, "unknown"),
    ],
)
def test_bad_inputs_are_not_scored(price, cost, side):
    with pytest.raises(ValueError):
        advance({}, quote("10:00:00", price), side, cost)
