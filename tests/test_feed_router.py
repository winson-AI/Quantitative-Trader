"""Deterministic CFFEX live-source routing. All external feed calls are mocked."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from quant import feed_router as router

_NOW = datetime.fromisoformat("2026-12-18T10:00:03+08:00")
_DAY = "2026-12-18"
_MONTH = "IH2703"


@pytest.fixture
def feeds(monkeypatch):
    providers = SimpleNamespace(
        east=Mock(return_value={}),
        tq=Mock(return_value={}),
        vendor=Mock(return_value={}),
        minutes=Mock(return_value={}),
    )
    monkeypatch.setattr(router.eastmoney_futures, "fetch_universe", providers.east)
    monkeypatch.setattr(router.alternate_futures, "fetch_quotes", providers.tq)
    monkeypatch.setattr(router.vendor_futures, "fetch_quotes", providers.vendor)
    monkeypatch.setattr(router.alternate_futures, "fetch_bundle", providers.minutes)
    return providers


def _quote(symbol, *, age=0, price=2726.4, **overrides):
    stamp = (_NOW - timedelta(seconds=age)).strftime("%Y-%m-%d %H:%M:%S")
    return {
        "symbol": symbol,
        "time": stamp,
        "price": price,
        "open": 2711.6,
        "high": 2727.2,
        "low": 2708,
        "prev_close": 2708.8,
        "oi": 55724,
        "volume": 23791,
        "bid": price - 0.2,
        "ask": price + 0.2,
        "bid_size": 3,
        "ask_size": 2,
        "upper_limit": 2978.2,
        "lower_limit": 2437,
        **overrides,
    }


def _item(pin=None, day=_DAY):
    item = {
        "quote": None,
        "route_issue": "",
        "minute_source": "新浪",
        "live_sources": [],
    }
    if pin:
        item["binding"] = {"date": day, "contract": pin}
    return item


def _bar(clock, price=2726.4, day=_DAY):
    return {
        "time": f"{day} {clock}:00",
        "open": price,
        "close": price,
        "high": price + 0.2,
        "low": price - 0.2,
        "volume": 10,
        "oi": 55724,
    }


def test_unique_same_day_binding_never_relies_on_last_price_alone(feeds):
    items = {"IH0": _item()}
    feeds.east.return_value = {
        _MONTH: _quote(_MONTH),
        "IH2612": _quote("IH2612", oi=12000),
        "IF2703": _quote("IF2703"),
    }
    primary = {"IH0": _quote("IH0")}
    result = router.route(items, primary, _NOW, {})
    assert items["IH0"]["binding"] == {"date": _DAY, "contract": _MONTH}
    assert result["IH0"] == {**primary["IH0"], "provider": "新浪", "contract": _MONTH}
    assert items["IH0"]["live_sources"] == ["新浪", "东方财富"]
    feeds.east.assert_called_once()
    feeds.tq.assert_not_called()
    feeds.vendor.assert_not_called()
    feeds.minutes.assert_not_called()


@pytest.mark.parametrize("pin_date", [None, "2026-12-17"])
def test_ambiguous_or_cross_date_month_never_becomes_an_unattended_fallback(
    feeds, pin_date
):
    items = {"IH0": _item(_MONTH, pin_date) if pin_date else _item()}
    feeds.east.return_value = {s: _quote(s) for s in (_MONTH, "IH2612")}
    router.route(items, {"IH0": _quote("IH0")}, _NOW, {})
    assert items["IH0"].get("binding", {}).get("date") != _DAY
    assert not router.route(items, {}, _NOW, {})
    feeds.tq.assert_not_called()
    feeds.vendor.assert_not_called()


@pytest.mark.parametrize("primary_age", [None, 26])
def test_missing_or_stale_primary_uses_bound_month_then_recovers(feeds, primary_age):
    items = {"IH0": _item(_MONTH)}
    primary = {} if primary_age is None else {"IH0": _quote("IH0", age=primary_age)}
    east = _quote(_MONTH, age=1, price=2726.6)
    feeds.east.return_value = {_MONTH: east}
    fallback = router.route(items, primary, _NOW, {})["IH0"]
    assert fallback == {
        **east,
        "symbol": "IH0",
        "provider": "东方财富",
        "contract": _MONTH,
    }
    items["IH0"]["quote"] = fallback
    recovered = router.route(items, {"IH0": _quote("IH0")}, _NOW, {})["IH0"]
    assert recovered["provider"] == "新浪" and recovered["contract"] == _MONTH
    feeds.tq.assert_not_called()
    feeds.vendor.assert_not_called()


def test_bound_month_with_different_open_cannot_replace_late_primary(feeds):
    items = {"IH0": _item(_MONTH)}
    feeds.east.return_value = {_MONTH: _quote(_MONTH, open=2712.4)}
    primary = {"IH0": _quote("IH0", age=30)}
    result = router.route(items, primary, _NOW, {})
    # A stale primary may be returned for diagnostics to the outer freshness gate.
    assert "IH0" not in result or result["IH0"] == primary["IH0"]
    assert not items["IH0"]["live_sources"]


def test_conflicting_same_day_binding_is_quarantined_even_after_primary_drops(feeds):
    items = {"IH0": _item("IH2612")}
    items["IH0"]["anchor"] = {"price": 2750}
    feeds.east.return_value = {
        _MONTH: _quote(_MONTH),
        "IH2612": _quote("IH2612", oi=1234),
    }
    assert "IH0" not in router.route(items, {"IH0": _quote("IH0")}, _NOW, {})
    assert items["IH0"]["route_issue"] and not items["IH0"].get("binding")
    assert items["IH0"]["anchor"] is None
    assert "IH0" not in router.route(items, {}, _NOW, {})
    assert not items["IH0"]["live_sources"]
    recovered = router.route(items, {"IH0": _quote("IH0")}, _NOW, {})
    assert recovered["IH0"]["contract"] == _MONTH
    assert not items["IH0"]["route_issue"]


@pytest.mark.parametrize("age,expected", [(25, "东方财富"), (26, "天勤"), (-1, "天勤")])
def test_explicit_contract_rejects_future_or_expired_secondary(feeds, age, expected):
    items = {_MONTH: _item()}
    feeds.east.return_value = {_MONTH: _quote(_MONTH, age=age)}
    feeds.tq.return_value = {_MONTH: _quote(_MONTH)}
    result = router.route(items, {}, _NOW, {})
    assert result[_MONTH]["provider"] == expected
    assert result[_MONTH]["contract"] == _MONTH
    feeds.vendor.assert_not_called()


def test_no_regression_to_a_quote_older_than_last_recorded(feeds):
    items = {_MONTH: {**_item(), "quote": _quote(_MONTH, age=5)}}
    feeds.east.return_value = {_MONTH: _quote(_MONTH, age=6)}
    assert _MONTH not in router.route(items, {}, _NOW, {})


@pytest.mark.parametrize(
    "vote,provider,sources",
    [
        (2726.4, "新浪", ["新浪", "天勤"]),
        (2727.0, "东方财富", ["东方财富", "天勤"]),
    ],
)
def test_independent_tie_breaker_must_confirm_exact_time_volume_and_price(
    feeds, vote, provider, sources
):
    items = {"IH0": _item()}
    feeds.east.return_value = {_MONTH: _quote(_MONTH, price=2727)}
    feeds.tq.return_value = {_MONTH: _quote(_MONTH, price=vote)}
    result = router.route(items, {"IH0": _quote("IH0")}, _NOW, {})
    assert result["IH0"]["provider"] == provider and result["IH0"]["price"] == vote
    assert items["IH0"]["live_sources"] == sources
    feeds.tq.assert_called_once_with([_MONTH])
    feeds.vendor.assert_not_called()


@pytest.mark.parametrize(
    "third", [None, {"price": 2726.8}, {"age": 1}, {"volume": 23790}]
)
def test_conflict_without_matching_vote_suppresses_only_that_symbol(feeds, third):
    items = {"IH0": _item(), "IF0": _item()}
    items["IH0"]["live_sources"] = ["新浪"]
    feeds.east.return_value = {
        _MONTH: _quote(_MONTH, price=2727),
        "IF2703": _quote("IF2703"),
    }
    if third:
        feeds.tq.return_value = {_MONTH: _quote(_MONTH, **third)}
    primary = {"IH0": _quote("IH0"), "IF0": _quote("IF0")}
    result = router.route(items, primary, _NOW, {})
    assert set(result) == {"IF0"} and result["IF0"]["provider"] == "新浪"
    assert "冲突" in items["IH0"]["route_issue"]
    assert items["IH0"]["live_sources"] == []
    assert not items["IF0"]["route_issue"]
    feeds.tq.assert_called_once_with([_MONTH])


def test_distinct_trade_in_same_second_does_not_trigger_vote(feeds):
    items = {_MONTH: _item()}
    feeds.east.return_value = {_MONTH: _quote(_MONTH, price=2727, volume=23792)}
    primary = {_MONTH: _quote(_MONTH)}
    assert router.route(items, primary, _NOW, {})[_MONTH]["provider"] == "新浪"
    feeds.tq.assert_not_called()


def test_provider_outages_fall_back_to_last_available_fresh_month(feeds):
    items = {"IH0": _item(_MONTH), "IC0": _item()}
    feeds.east.side_effect = ValueError("offline")
    feeds.tq.side_effect = TimeoutError()
    feeds.vendor.return_value = {_MONTH: _quote(_MONTH)}
    result = router.route(items, {}, _NOW, {})
    assert set(result) == {"IH0"} and result["IH0"]["provider"] == "唯爱期货"
    feeds.vendor.assert_called_once_with([_MONTH])


@pytest.mark.parametrize("current", [[], [_bar("09:58")], [_bar("10:00", price=2727)]])
def test_minute_recovery_replaces_whole_current_day_and_keeps_prior_history(
    feeds, current
):
    items = {"IH0": _item(_MONTH), _MONTH: _item()}
    previous = _bar("15:00", day="2026-12-17")
    alternate = [_bar("09:59"), _bar("10:00")]
    feeds.minutes.return_value = {_MONTH: [_bar("15:00", day="2026-12-16"), *alternate]}
    bars = {"IH0": [previous, *current], _MONTH: list(current)}
    primary = {s: _quote(s, age=3) for s in items}
    router.route(items, primary, _NOW, bars)
    feeds.minutes.assert_called_once_with([_MONTH], _NOW, count=240)
    assert bars == {"IH0": [previous, *alternate], _MONTH: alternate}
    assert all(item["minute_source"] == "天勤" for item in items.values())


@pytest.mark.parametrize(
    "replacement",
    [
        [],
        [_bar("15:00", day="2026-12-17")],
        [_bar("09:58")],
        [_bar("10:01")],
        [_bar("10:00", price=2727)],
    ],
)
def test_backup_minutes_cannot_be_stale_ahead_or_contradict_same_second_quote(
    feeds, replacement
):
    items = {_MONTH: _item()}
    feeds.minutes.return_value = {_MONTH: replacement}
    bars = {_MONTH: []}
    router.route(items, {_MONTH: _quote(_MONTH, age=3)}, _NOW, bars)
    assert bars[_MONTH] == [] and items[_MONTH]["minute_source"] == "新浪"


def test_current_minutes_use_no_backup(feeds):
    bars = {_MONTH: [_bar("10:00")]}
    router.route({_MONTH: _item()}, {_MONTH: _quote(_MONTH)}, _NOW, bars)
    feeds.minutes.assert_not_called()


def test_query_symbols_includes_current_month_quarters_and_year_rollover_once():
    original = ["IH0", "IF2703", "IF0"]
    symbols = router.query_symbols(original, _NOW)
    assert symbols[:3] == original
    assert len(symbols) == len(set(symbols))
    for root in ("IH", "IF"):
        assert {root + x for x in ("2612", "2701", "2702", "2703", "2706")} <= set(
            symbols
        )
    assert router.query_symbols(["IF2703"], _NOW) == ["IF2703"]


def test_sina_month_can_pin_identity_but_never_counts_as_a_second_vote(feeds):
    items = {"IH0": _item()}
    primary = {"IH0": _quote("IH0"), _MONTH: _quote(_MONTH)}
    first = router.route(items, primary, _NOW, {})
    assert first["IH0"]["contract"] == _MONTH
    assert items["IH0"]["live_sources"] == ["新浪"]
    assert items["IH0"]["binding"] == {"date": _DAY, "contract": _MONTH}
    feeds.east.return_value = {_MONTH: _quote(_MONTH, price=2727)}
    assert not router.route(items, primary, _NOW, {})
    assert "冲突" in items["IH0"]["route_issue"]
    feeds.east.return_value = {_MONTH: _quote(_MONTH)}
    assert router.route(items, primary, _NOW, {})["IH0"]["provider"] == "新浪"
    assert not items["IH0"]["route_issue"]


def test_fresh_quote_conflict_cannot_be_hidden_by_an_older_backup_minute(feeds):
    items = {_MONTH: _item()}
    feeds.minutes.return_value = {_MONTH: [_bar("09:59")]}
    original = [_bar("10:00", price=2727)]
    bars = {_MONTH: original.copy()}
    router.route(items, {_MONTH: _quote(_MONTH, age=3)}, _NOW, bars)
    assert bars[_MONTH] == original
    assert items[_MONTH]["minute_source"] == "新浪"


def test_missing_binding_or_wrong_month_cannot_inject_unrelated_minutes(feeds):
    items = {"IH0": _item(), "IF2701": _item()}
    feeds.minutes.return_value = {"IH2703": [_bar("10:00")], "IF2703": [_bar("10:00")]}
    bars = {"IH0": [], "IF2701": []}
    router.route(items, {s: _quote(s) for s in items}, _NOW, bars)
    assert bars == {"IH0": [], "IF2701": []}
    feeds.minutes.assert_called_once_with(["IF2701"], _NOW, count=240)


@pytest.mark.parametrize(
    "quantity_time,accepted", [("10:00:03", True), ("10:00:02", False)]
)
def test_fallback_tie_breaker_rejects_volume_from_another_instant(
    feeds, quantity_time, accepted
):
    items = {_MONTH: _item()}
    feeds.east.return_value = {_MONTH: _quote(_MONTH, price=2727)}
    feeds.tq.side_effect = TimeoutError()
    feeds.vendor.return_value = {
        _MONTH: _quote(_MONTH, price=2727, quantity_time=f"{_DAY} {quantity_time}")
    }
    result = router.route(items, {_MONTH: _quote(_MONTH)}, _NOW, {})
    feeds.vendor.assert_called_once_with([_MONTH])
    if accepted:
        assert result[_MONTH]["price"] == 2727
        assert items[_MONTH]["live_sources"] == ["东方财富", "唯爱期货"]
    else:
        assert _MONTH not in result
        assert "冲突" in items[_MONTH]["route_issue"]
