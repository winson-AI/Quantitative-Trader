"""Offline provenance, rollover, delivery and holdout tests for one-night data."""

from copy import deepcopy
from datetime import datetime, timedelta
from unittest.mock import Mock

import httpx
import pytest

from quant import reconcile, sentinel_review, store
from quant import swing_data as sd

OLD, NEXT, FAR = "IF2606", "IF2609", "IF2612"
DAYS = ["2026-06-15", "2026-06-16", "2026-06-17", "2026-06-18"]
NOW = datetime.fromisoformat("2026-06-18T15:01:00+08:00")
PRICES = {OLD: 4000, NEXT: 4030, FAR: 4060}


def bars(code, day):
    result = []
    p = PRICES[code]
    for opening in ("09:30", "13:00"):
        start = datetime.fromisoformat(f"{day} {opening}")
        for i in range(1, 121):
            result.append(
                {
                    "time": (start + timedelta(minutes=i)).isoformat(" "),
                    "open": p,
                    "high": p + 0.4,
                    "low": p - 0.4,
                    "close": p + 0.2,
                    "volume": 10,
                    "oi": 8000,
                }
            )
    return result


def row(code, day):
    return {"day": day, "contract": code, "bars": bars(code, day)}


def official(day):
    return {
        c: dict(
            reconcile._summary(bars(c, day)), date=day, contract=c, provider="中金所"
        )
        for c in PRICES
    }


def unexpected(*args, **kwargs):
    pytest.fail("unexpected network or cross-sample access")


@pytest.fixture
def feeds(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB", tmp_path / "offline.sqlite3")
    store.init()
    monkeypatch.setattr(httpx, "get", unexpected)
    monkeypatch.setattr(sd.alternate_futures, "connect", unexpected)
    monkeypatch.setattr(sd.learning_data, "_exchange", official)
    download = Mock(
        side_effect=lambda code, now, count, *, through: bars(code, through)
    )
    monkeypatch.setattr(sd.alternate_futures, "fetch_history", download)
    return download


@pytest.mark.parametrize("prefix", ["IF", "IH", "IC", "IM"])
def test_delivery_calendar_is_known_without_observing_a_future_price(prefix):
    assert sd.expiry(prefix + "2402") == "2024-02-19"
    assert sd.expiry(prefix + "2606") == "2026-06-22"
    assert sd.expiry(prefix + "2612") == "2026-12-18"
    assert sd.expiry(prefix + "2703") == "2027-03-19"


@pytest.mark.parametrize("code", ["IF0", "IF2613", "AG2606", "IH2906", None])
def test_bad_or_uncovered_expiry_fails_closed(code):
    with pytest.raises(ValueError):
        sd.expiry(code)


def test_development_keeps_only_previous_two_known_months_and_rechecks_cache(
    feeds, monkeypatch
):
    def history(symbol, days, now):
        assert symbol == "IF0" and days == DAYS and now == NOW
        return [row(c, d) for c, d in zip((OLD, NEXT, FAR, FAR), days, strict=True)]

    monkeypatch.setattr(sd.learning_data, "history", history)
    monkeypatch.setattr(sentinel_review, "_current", unexpected)
    result = sd.load("IF0", DAYS, NOW)
    assert [set(r["previous"]) for r in result] == [set(), {OLD}, {OLD, NEXT}, {NEXT}]
    assert result[2]["bars"] == bars(FAR, DAYS[2])
    assert result[2]["previous"][OLD] == bars(OLD, DAYS[2])
    assert result[2]["previous"][NEXT] == bars(NEXT, DAYS[2])
    assert result[0]["expiry"] == "2026-06-22"
    assert all(
        c.args[2] == 240 and c.kwargs["through"] in DAYS for c in feeds.call_args_list
    )
    assert sd.load("IF0", DAYS, NOW) == result
    assert feeds.call_count == 4
    cached = store.get("swing_minutes/" + OLD, DAYS[1])
    cached["bars"][20]["volume"] += 1
    store.write("swing_minutes/" + OLD, DAYS[1], cached)
    assert sd.load("IF0", DAYS, NOW) == result
    assert feeds.call_count == 5
    assert feeds.call_args.args == (OLD, NOW, 240)
    assert feeds.call_args.kwargs == {"through": DAYS[1]}


def test_expiry_still_supplies_exit_minutes_but_never_a_post_expiry_tape(
    feeds, monkeypatch
):
    dates = ["2026-06-18", "2026-06-22", "2026-06-23"]
    now = datetime.fromisoformat("2026-06-23T15:00:00+08:00")
    history = [row(c, d) for c, d in zip((OLD, NEXT, NEXT), dates, strict=True)]
    monkeypatch.setattr(sd.learning_data, "history", Mock(return_value=history))
    records = sd.load("IF0", dates, now)
    assert records[1]["previous"] == {OLD: bars(OLD, dates[1])}
    assert records[2]["previous"] == {}
    feeds.assert_called_once_with(OLD, now, 240, through=dates[1])


@pytest.mark.parametrize(
    "field",
    [
        "open",
        "high",
        "low",
        "price",
        "volume",
        "oi",
        "contract",
        "date",
        "expiry",
        "missing",
    ],
)
def test_prior_month_never_uses_an_unverified_day(field, feeds, monkeypatch):
    d = DAYS[1]
    data = official(d)
    if field == "missing":
        del data[OLD]
    elif field in ("date", "expiry"):
        data[OLD][field] = DAYS[0]
    elif field == "contract":
        data[OLD][field] = NEXT
    else:
        data[OLD][field] += 1
    monkeypatch.setattr(sd.learning_data, "_exchange", lambda day: data)
    monkeypatch.setattr(sd.learning_data, "history", Mock(return_value=[row(NEXT, d)]))
    with pytest.raises(ValueError):
        sd.load("IF0", [d], NOW, previous_days=[row(OLD, DAYS[0])])
    assert not store.get("swing_minutes/" + OLD, d)


@pytest.mark.parametrize("issue", ["gap", "duplicate", "another_month", "invalid_ohlc"])
def test_old_month_requires_real_ordered_minutes(issue, feeds):
    day = DAYS[1]
    raw = bars(NEXT if issue == "another_month" else OLD, day)
    if issue == "gap":
        raw.pop(34)
    elif issue == "duplicate":
        raw[119] = raw[118]
    elif issue == "invalid_ohlc":
        raw[50]["high"] = raw[50]["low"]
    feeds.side_effect = None
    feeds.return_value = raw
    with pytest.raises(ValueError):
        sd._previous(OLD, day, NOW)
    assert not store.get("swing_minutes/" + OLD, day)


@pytest.fixture
def pair(feeds, monkeypatch):
    monkeypatch.setattr(sd.learning_data, "history", unexpected)
    validation = [
        {
            "day": d,
            "contract": c,
            "selected": "天勤",
            "sources": ["中金所", "天勤"],
            "close": PRICES[c] + 0.2,
            "volume": 2400,
            "oi": 8000,
        }
        for c, d in zip((NEXT, FAR), DAYS[2:], strict=True)
    ]
    review = sentinel_review.refresh(
        "IF0", bars(NEXT, DAYS[2]) + bars(FAR, DAYS[3]), 1, NOW, validation=validation
    )
    assert not review["error"]
    return store.get("learning_input", "IF0")["bars"]


def test_holdout_uses_exact_review_and_frozen_two_day_context_only(pair, feeds):
    prior = [row(OLD, d) for d in DAYS[:2]]
    original = deepcopy(prior)
    result = sd.load("IF0", DAYS[2:], NOW, pair=pair, previous_days=prior)
    assert [r["day"] for r in result] == DAYS[2:]
    assert [r["contract"] for r in result] == [NEXT, FAR]
    assert result[0]["bars"] + result[1]["bars"] == pair
    assert result[0]["previous"] == {OLD: bars(OLD, DAYS[2])}
    assert result[1]["previous"] == {c: bars(c, DAYS[3]) for c in (OLD, NEXT)}
    assert prior == original
    assert feeds.call_count == 3


@pytest.mark.parametrize(
    "issue", ["id", "digest", "sources", "changed", "contract", "stale"]
)
def test_holdout_fails_before_any_roll_download_if_proof_changes(issue, pair, feeds):
    state = store.get("sentinel_review", "IF0")
    saved = store.get("learning_input", "IF0")
    if issue in ("id", "digest"):
        saved[issue] = "changed"
    elif issue == "sources":
        state["latest"]["validation"][0]["sources"] = ["天勤"]
    elif issue == "contract":
        state["latest"]["validation"][0]["contract"] = "IH2609"
    elif issue == "stale":
        state["error"] = "待核验"
    else:
        pair[10]["high"] += 1
    store.write("sentinel_review", "IF0", state)
    store.write("learning_input", "IF0", saved)
    with pytest.raises(ValueError):
        sd.load("IF0", DAYS[2:], NOW, pair=pair, previous_days=[row(OLD, DAYS[1])])
    feeds.assert_not_called()


def test_development_and_holdout_must_be_adjacent_and_completed(feeds, monkeypatch):
    monkeypatch.setattr(sd.learning_data, "history", unexpected)
    for dates, previous in [
        (DAYS[2:], [row(OLD, DAYS[0])]),
        (DAYS[2:], [row(OLD, DAYS[2])]),
        (DAYS[3:], [row(OLD, d) for d in DAYS[:3]]),
        (["2026-06-22"], []),
        (DAYS[::2], []),
    ]:
        with pytest.raises(ValueError):
            sd.load("IF0", dates, NOW, previous_days=previous)
    feeds.assert_not_called()
