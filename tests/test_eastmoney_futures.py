"""Eastmoney wire formats, including the 2026-12-18 IH2703 close."""

from datetime import UTC, datetime

import httpx
import pytest

from quant import eastmoney_futures as east

_NOW = datetime(2026, 12, 18, 7, tzinfo=UTC)
_CLOSE = "2026-12-18 15:00:00"
_HIST = "2026-12-17 15:00,0.0,2708.8,2710.0,2708.8,169,137373000.0,2707.98,49714,0.0,15840,12868311232.0"
_AUCTION = "2026-12-18 09:30,2711.6,2711.6,2711.6,2711.6,112,91109760.0,2711.60,49678,0.0,112,91109760.0"
_FIRST = "2026-12-18 09:31,2713.0,2714.2,2715.0,2711.4,1242,1010840400.0,2712.83,49582,0.0,1354,1101950160.0"
_LAST = "2026-12-18 15:00,2726.8,2726.4,2727.2,2725.4,326,266640660.0,2717.50,55724,0.0,23791,19395628500.0"


def _stub(monkeypatch, payload, status=200):
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        return httpx.Response(status, request=httpx.Request("GET", url), json=payload)

    monkeypatch.setattr(httpx, "get", get)
    return calls


def _row(symbol="IH2703", **changes):
    return {
        "sc": 220,
        "uid": "CFFEX|" + symbol,
        "dm": symbol,
        "utime": 1797579211,
        "kpsj": 1797557400,
        "spsj": 1797577200,
        "p": 2726.4,
        "o": 2711.6,
        "h": 2727.2,
        "l": 2708,
        "qrspj": 2708.8,
        "zjsj": 2707.6,
        "zt": 2978.2,
        "dt": 2437,
        "vol": 23791,
        "ccl": 55724,
        "mrj": 2726.4,
        "mrl": 3,
        "mcj": 2727,
        "mcl": 2,
        **changes,
    }


def _trends(*rows):
    return {"rc": 0, "data": {"market": 220, "code": "IH2703", "trends": list(rows)}}


def test_explicit_dated_universe_separates_update_and_close(monkeypatch):
    rows = [
        _row("IHM"),
        _row(),
        _row("IF2703", utime=1797557401),
        _row("IF2701", uid="CFFEX|IF2703"),
        _row("T2703"),
    ]
    requests = _stub(monkeypatch, {"total": len(rows), "list": rows})
    actual = east.fetch_universe()
    assert len(requests) == 1 and set(actual) == {"IH2703", "IF2703"}
    assert actual["IH2703"] == {
        "symbol": "IH2703",
        "time": _CLOSE,
        "provider_time": "2026-12-18 15:33:31",
        "price": 2726.4,
        "open": 2711.6,
        "high": 2727.2,
        "low": 2708,
        "prev_close": 2708.8,
        "upper_limit": 2978.2,
        "lower_limit": 2437,
        "volume": 23791,
        "oi": 55724,
        "bid": 2726.4,
        "ask": 2727,
        "bid_size": 3,
        "ask_size": 2,
    }
    assert actual["IF2703"]["time"] == "2026-12-18 09:30:01"
    assert east.fetch_quotes(["IH0", "IF0", "IM0", "IC0"]) == {}
    assert len(requests) == 1
    assert set(east.fetch_quotes(["IH2703", "IF2701"])) == {"IH2703"}


@pytest.mark.parametrize(
    "bad",
    [
        {"sc": 8},
        {"dm": "BAD"},
        {"uid": "CFFEX|IH2612"},
        {"utime": 1797579211 + 86400},
        {"utime": 1797566400},
        {"kpsj": 1797557401},
        {"p": "NaN"},
        {"p": 2800},
        {"ccl": -1},
        {"zt": 2725},
        {"mrj": 2740},
        {"mcj": 0},
        {"mrl": 0.5},
    ],
)
def test_invalid_quotes_do_not_pollute_other_contracts(monkeypatch, bad):
    _stub(monkeypatch, {"total": 2, "list": [_row(**bad), _row("IM2703")]})
    assert list(east.fetch_universe()) == ["IM2703"]


def test_ambiguous_or_incomplete_quote_list(monkeypatch):
    _stub(monkeypatch, {"total": 2, "list": [_row(), _row()]})
    with pytest.raises(ValueError):
        east.fetch_universe()
    _stub(monkeypatch, {"total": 72, "list": [_row()]})
    with pytest.raises(ValueError):
        east.fetch_universe()


def test_unique_same_day_matching_uses_non_disputed_fields(monkeypatch):
    rows = [_row(), _row("IH2612", ccl=12000), _row("IF2703")]
    _stub(monkeypatch, {"total": len(rows), "list": rows})
    all_quotes = east.fetch_universe()
    primary = dict(all_quotes["IH2703"], symbol="IH0", price=2727)
    assert east.matching_contract("IH0", primary, all_quotes) == "IH2703"
    assert (
        east.matching_contract(
            "IH0", dict(primary, time="2026-12-17 15:00:00"), all_quotes
        )
        is None
    )
    assert east.matching_contract("IH0", dict(primary, volume=3000), all_quotes) is None
    assert east.matching_contract("IH0", dict(primary, oi=0), all_quotes) is None
    assert east.matching_contract("IF0", primary, all_quotes) is None
    all_quotes["IH2612"]["oi"] = 55724
    assert east.matching_contract("IH0", primary, all_quotes) is None


def test_transaction_summary_is_a_separate_observation(monkeypatch):
    _stub(
        monkeypatch,
        {
            "mx": [
                {
                    "uid": "CFFEX|IH2703",
                    "dm": "IH2703",
                    "sc": 220,
                    "utime": 1797577200,
                    "p": 2726.4,
                    "vol": 2,
                }
            ]
        },
    )
    assert east.fetch_last_trade("IH2703") == {
        "time": _CLOSE,
        "symbol": "IH2703",
        "price": 2726.4,
        "volume": 2,
    }
    with pytest.raises(ValueError):
        east.fetch_last_trade("IH2612")


def test_missing_opens_not_imputed_and_auction_excluded(monkeypatch):
    calls = _stub(monkeypatch, _trends(_HIST, _AUCTION, _LAST))
    rows = east.fetch_rows("IH2703", _NOW)
    assert len(calls) == 1 and "secid=220.IH2703" in calls[0]
    assert rows == [
        {
            "time": "2026-12-17 15:00:00",
            "open": None,
            "high": 2710,
            "low": 2708.8,
            "close": 2708.8,
            "volume": 169,
            "oi": 49714,
        },
        {
            "time": _CLOSE,
            "open": 2726.8,
            "high": 2727.2,
            "low": 2725.4,
            "close": 2726.4,
            "volume": 326,
            "oi": 55724,
        },
    ]
    assert east.fetch_minutes("IH2703", _NOW) == rows[1:]
    early = datetime.fromisoformat("2026-12-18T14:59:59+08:00")
    assert east.fetch_rows("IH2703", early) == rows[:1]
    assert east.fetch_minutes("IH2703", early) == []


def test_auction_merges_only_into_first_minute_with_confirmed_volume(monkeypatch):
    _stub(monkeypatch, _trends(_AUCTION, _FIRST))
    assert east.fetch_minutes("IH2703", _NOW) == [
        {
            "time": "2026-12-18 09:31:00",
            "open": 2711.6,
            "high": 2715,
            "low": 2711.4,
            "close": 2714.2,
            "volume": 1354,
            "oi": 49582,
        }
    ]
    _stub(monkeypatch, _trends(_AUCTION, _FIRST.replace(",1354,", ",1242,")))
    with pytest.raises(ValueError):
        east.fetch_minutes("IH2703", _NOW)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        _trends(),
        _trends(None),
        _trends(_LAST, _HIST),
        _trends(_LAST, _LAST),
        _trends(_LAST.replace("55724", "-")),
        _trends(_LAST.replace("55724", "2.2")),
        _trends(_LAST.replace("326", "-1")),
        _trends(_LAST.replace("2726.8", "2900")),
        _trends(_LAST.replace("2726.4", "nan")),
        _trends(_LAST.replace("15:00", "12:00")),
        _trends(_LAST.replace("12-18", "10-01")),
        {"rc": 0, "data": {"code": "IHM", "market": 220, "trends": [_LAST]}},
        {"rc": 0, "data": {"code": "IH2703", "market": 8, "trends": [_LAST]}},
        _trends("2026-12-18 15:00,2726.8,2726.4,2727.2,2725.4,326"),
    ],
)
def test_malformed_history_fails_closed(monkeypatch, payload):
    _stub(monkeypatch, payload)
    with pytest.raises(ValueError):
        east.fetch_rows("IH2703", _NOW)


def test_symbol_validation_and_feed_failure(monkeypatch):
    calls = _stub(monkeypatch, {}, 503)
    for symbol in ("IH0", "IFM", "IF2700", "IM2713", "IC2701&ndays=1", "IH260"):
        with pytest.raises(ValueError):
            east.fetch_rows(symbol, _NOW)
    with pytest.raises(ValueError):
        east.fetch_rows("IH2703", _NOW.replace(tzinfo=None))
    assert not calls
    with pytest.raises(ValueError):
        east.fetch_universe()
    with pytest.raises(ValueError):
        east.fetch_minutes("IH2703", _NOW)
