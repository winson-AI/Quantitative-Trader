"""Two complete CFFEX sessions, no network access or production DB."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest

from quant import intraday, store
from quant.sentinel_review import needs_update, refresh, summary

_FRI = datetime.fromisoformat("2026-12-18T07:00:00Z")  # 15:00 in Shanghai
_MON = _FRI + timedelta(days=3)
_TUE = _FRI + timedelta(days=4)
_PAIR = ["2026-12-17", "2026-12-18"]


@pytest.fixture(autouse=True)
def isolated_store(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB", tmp_path / "review.sqlite")
    store.init()


def _day(day):
    output = []
    for opening, direction in (("09:30", 1), ("13:00", -1)):
        start = datetime.fromisoformat(day + " " + opening)
        for i in range(1, 121):
            price = 3900 + i * direction
            output.append(
                {
                    "time": (start + timedelta(minutes=i)).isoformat(" "),
                    "open": price,
                    "high": price + 0.2,
                    "low": price - 0.2,
                    "close": price,
                    "volume": 10,
                    "oi": 12000 + i,
                }
            )
    return output


def _pair():
    return _day(_PAIR[0]) + _day(_PAIR[1])


def _call(stamp, side, status, **extra):
    store.write(
        "sentinel_calls/IF0",
        stamp,
        {"time": stamp, "side": side, "status": status, **extra},
    )


def test_first_valid_session_pair_replays_only_closed_dates():
    assert summary("IF0") == {
        "latest": None,
        "history": [],
        "error": "",
        "next_date": "",
    }
    assert needs_update("IF0", 1, _FRI)
    bars = _day("2026-12-16") + _pair() + _day("2026-12-21")[:15]
    now = _MON - timedelta(hours=5)
    result = refresh("IF0", bars, 1, now)
    report = result["latest"]
    assert result == summary("IF0")
    assert not result["error"] and not result["history"]
    assert report["dates"] == _PAIR
    assert report["start"] == _PAIR[0] and report["through"] == _PAIR[1]
    assert report["created"] == "2026-12-21T10:00:00+08:00"
    assert len(report["fingerprint"]) == 64 and report["revision"] == 1
    assert report["minutes"] == 480
    assert report["replay"] == intraday.replay(_pair(), 1)
    assert report["replay"]["windows"] == 80
    assert (
        report["replay"]["long"]["samples"]
        == report["replay"]["short"]["samples"]
        == 40
    )
    assert report["journal"]["samples"] == 0
    assert "bars" not in report
    assert result["next_date"] == "2026-12-22"
    assert not needs_update("IF0", 1, now)
    assert needs_update("IC0", 1, now)


def test_two_closes_cadence_and_weekend():
    initial = refresh("IF0", _pair(), 1, _FRI)
    more = _pair() + _day("2026-12-21")
    assert not needs_update("IF0", 1, _FRI + timedelta(days=2))
    assert not needs_update("IF0", 1, _MON)
    assert not needs_update("IF0", 1, _TUE - timedelta(seconds=1))
    assert refresh("IF0", more, 1, _MON) == initial
    assert needs_update("IF0", 1, _TUE)
    next_result = refresh("IF0", more + _day("2026-12-22"), 1, _TUE)
    assert next_result["latest"]["dates"] == ["2026-12-21", "2026-12-22"]
    assert next_result["latest"]["revision"] == 1
    assert next_result["history"] == [initial["latest"]]
    assert next_result["next_date"] == "2026-12-24"


def test_holiday_and_catch_up_use_latest_known_pair():
    clock = datetime.fromisoformat("2026-09-30T15:00:00+08:00")
    initial = refresh("IF2701", _day("2026-09-29") + _day("2026-09-30"), 1, clock)
    assert initial["next_date"] == "2026-10-09"
    assert not needs_update("IF2701", 1, clock + timedelta(days=8))
    assert needs_update("IF2701", 1, clock + timedelta(days=9))
    result = refresh("IF2701", _pair(), 1, _FRI)
    assert result["latest"]["dates"] == _PAIR
    assert result["history"] == [initial["latest"]]


def test_cost_and_corrections_are_immutable_and_idempotent():
    bars = _pair()
    initial = refresh("IF0", bars, 1, _FRI)
    assert refresh("IF0", bars, 1.0, _FRI + timedelta(seconds=1), force=True) == initial
    assert needs_update("IF0", 2, _FRI)
    cost = refresh("IF0", bars, 2, _FRI + timedelta(seconds=2))
    assert cost["latest"]["replay"]["net"] == initial["latest"]["replay"]["net"] - 80
    assert cost["latest"]["revision"] == 2
    assert cost["history"] == [initial["latest"]]
    corrected = [dict(b) for b in bars]
    corrected[0]["oi"] += 1
    result = refresh("IF0", corrected, 2, _FRI + timedelta(seconds=3))
    assert result["latest"]["revision"] == 3
    assert result["latest"]["replay"] == cost["latest"]["replay"]
    assert result["latest"]["fingerprint"] != cost["latest"]["fingerprint"]
    assert result["history"] == [cost["latest"], initial["latest"]]
    assert (
        refresh("IF0", corrected, 2, _FRI + timedelta(seconds=4), force=True) == result
    )
    # Reverting to a known identical input reuses its original archive entry.
    previous = refresh("IF0", bars, 1, _FRI + timedelta(seconds=5))
    assert previous["latest"] == initial["latest"]
    assert previous["history"] == [result["latest"], cost["latest"]]


def test_recorded_outcomes_not_repriced_or_replaced_by_replay():
    _call("2026-12-16 10:00:00", "long", "已复核", net=1000)
    _call("2026-12-17 10:00:00", "long", "已复核", net=2.4, cost=0.2)
    _call(
        "2026-12-17 10:05:00",
        "short",
        "已复核",
        net=-0.6,
        cost=1.5,
        observation="仅观察",
    )
    _call("2026-12-17 10:10:00", "short", "漏评")
    _call("2026-12-18 10:15:00", "short", "已复核", net=0)
    _call("2026-12-18 14:55:00", "long", "待复核")
    _call("2026-12-21 10:00:00", "short", "已复核", net=100)
    initial = refresh("IF0", _pair(), 1, _FRI)
    journal = initial["latest"]["journal"]
    assert journal["samples"] == 3 and journal["net"] == 1.8 and journal["wins"] == 1
    assert (
        journal["observed"] == 1 and journal["pending"] == 1 and journal["missed"] == 1
    )
    assert journal["long"] == {
        "samples": 1,
        "wins": 1,
        "net": 2.4,
        "pending": 1,
        "missed": 0,
        "observed": 0,
    }
    assert journal["short"] == {
        "samples": 2,
        "wins": 0,
        "net": -0.6,
        "pending": 0,
        "missed": 1,
        "observed": 1,
    }
    assert needs_update("IF0", 1, _FRI)
    _call(
        "2026-12-18 14:55:00", "long", "已复核", net=-1.2, checked="2026-12-18 15:00:05"
    )
    assert refresh("IF0", _pair(), 1, _FRI) == initial
    later = _FRI + timedelta(seconds=6)
    settled = refresh("IF0", _pair(), 1, later)
    assert settled["latest"]["journal"]["pending"] == 0
    assert settled["latest"]["journal"]["net"] == 0.6
    assert settled["history"] == [initial["latest"]]
    assert not needs_update("IF0", 1, later)
    assert (
        refresh("IF0", _pair(), 10, later)["latest"]["journal"]
        == settled["latest"]["journal"]
    )
    assert refresh("IH0", _pair(), 10, later)["latest"]["journal"]["samples"] == 0


@pytest.mark.parametrize(
    "failure",
    [
        "empty",
        "missing",
        "duplicate",
        "misordered",
        "invalid",
        "future",
        "bad_volume",
        "previous",
    ],
)
def test_failed_input_preserves_verified_version_and_retries(failure):
    baseline = refresh("IC0", _pair(), 1, _FRI)
    bars = _pair()
    if failure == "empty":
        bars = []
    if failure == "missing":
        bars.pop(25)
    if failure == "duplicate":
        bars[25] = bars[24]
    if failure == "misordered":
        bars[25], bars[24] = bars[24], bars[25]
    if failure == "invalid":
        bars[240]["high"] = 1
    if failure == "future":
        bars += _day("2026-12-21")[:1]
    if failure == "bad_volume":
        bars[0]["volume"] = float("nan")
    if failure == "previous":
        bars = _day("2026-12-16") + _day("2026-12-17")
    bad = refresh("IC0", bars, 1, _FRI, force=True)
    assert bad["error"] and bad["latest"] == baseline["latest"]
    assert not bad["history"] and needs_update("IC0", 1, _FRI)
    assert refresh("IC0", _pair(), 1, _FRI) == baseline


def test_missing_latest_never_falls_back_to_older_complete_pair():
    result = refresh("IM0", _pair() + _day("2026-12-21")[:-1], 1, _MON)
    assert result["latest"] is None and result["error"]
    assert needs_update("IM0", 1, _MON)
    valid = refresh("IM0", _pair() + _day("2026-12-21"), 1, _MON)
    assert valid["latest"]["through"] == "2026-12-21"
    stale = refresh("IM0", _pair(), 1, _FRI, force=True)
    assert stale["latest"] == valid["latest"] and stale["error"]


def test_external_price_conflict_preserves_prior_and_blocks_fresh_review():
    prior = refresh("IF0", _pair(), 1, _FRI)
    problem = "同刻价格不一致"
    for bars in ([], _pair()):
        blocked = refresh("IF0", bars, 2, _FRI, force=True, problem=problem)
        assert blocked == {**prior, "error": problem}
        assert summary("IF0") == blocked and needs_update("IF0", 1, _FRI)
    assert refresh("IF0", _pair(), 1, _FRI) == prior


def test_journal_correction_is_audited_without_mutating_original_snapshot():
    stamp = "2026-12-18 10:00:00"
    _call(stamp, "long", "已复核", price=3920, exit=3921, net=0, cost=1)
    first = refresh("IF0", _pair(), 1, _FRI)
    _call(stamp, "long", "已复核", price=3921, exit=3922, net=0, cost=1)
    corrected = refresh("IF0", _pair(), 1, _FRI)
    assert corrected["latest"]["journal"] == first["latest"]["journal"]
    assert corrected["history"] == [first["latest"]]
    assert corrected["latest"]["revision"] == 2
    _call(stamp, "long", "已复核", net=None)
    failed = refresh("IF0", _pair(), 1, _FRI)
    assert failed["error"] and failed["latest"] == corrected["latest"]


def test_history_is_bounded_without_destroying_archive():
    bars = _pair()
    reports = [refresh("IF0", bars, i, _FRI)["latest"] for i in range(13)]
    assert summary("IF0")["history"] == reports[-2:-12:-1]
    assert len(store.items("sentinel_reviews/IF0")) == 13


def test_repeat_parallel_inputs_produce_one_immutable_version():
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(lambda _: refresh("IF0", _pair(), 1, _FRI, force=True), range(4))
        )
    assert all(r == results[0] for r in results)
    assert not results[0]["history"] and results[0]["latest"]["revision"] == 1
