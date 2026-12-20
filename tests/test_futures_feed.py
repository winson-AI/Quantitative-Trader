"""Offline CFFEX feed contract tests. No network calls."""

from datetime import UTC, datetime

import httpx
import pytest

from quant.futures_feed import fetch_minutes, fetch_quotes

_NOW = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)


def _stub(monkeypatch, payload, status=200):
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        data = (
            {"content": payload.encode("gb18030")}
            if isinstance(payload, str)
            else {"json": payload}
        )
        return httpx.Response(status, request=httpx.Request("GET", url), **data)

    monkeypatch.setattr(httpx, "get", get)
    return calls


def _quote(symbol="IF0", changes=None):
    row = ["0"] * 50
    row[0:5] = ["3926", "3941.6", "3883", "3913.2", "52804"]
    row[6] = "145979.000"
    row[9:11] = ["4296.6", "3515.4"]
    row[13:15] = ["3906.4", "3906.0"]
    row[16:18] = ["3911.8", "1"]
    row[26:28] = ["3913.4", "6"]
    row[36:38] = ["2026-12-18", "15:00:00"]
    row[-1] = "沪深300指数期货"
    for i, value in (changes or {}).items():
        row[i] = value
    return f'var hq_str_nf_{symbol}="{",".join(row)}";'


def _minute(clock="09:31:00", **kwargs):
    return {
        "d": f"2026-12-18 {clock}",
        "o": "3900.0",
        "h": "3903.4",
        "l": "3898.6",
        "c": "3902.2",
        "v": "194",
        "p": "115933",
        **kwargs,
    }


def test_batch_deduplicates_and_matches_symbols_by_name(monkeypatch):
    text = "\r\n".join(
        [_quote("IC0"), _quote("IF2701"), _quote(), 'var hq_str_nf_IM0="";']
    )
    calls = _stub(monkeypatch, text)
    results = fetch_quotes(
        ["IF0", "BAD", "IF2701", "IF0", "IM0", "IH0", "IF0,nf_IF2701"]
    )
    assert calls == ["https://hq.sinajs.cn/list=nf_IF0,nf_IF2701,nf_IM0,nf_IH0"]
    assert set(results) == {"IF0", "IF2701"}
    assert results["IF2701"] == {
        "symbol": "IF2701",
        "time": "2026-12-18 15:00:00",
        "open": 3926,
        "high": 3941.6,
        "low": 3883,
        "price": 3913.2,
        "prev_close": 3906.4,
        "volume": 52804,
        "oi": 145979,
        "bid": 3911.8,
        "ask": 3913.4,
        "bid_size": 1,
        "ask_size": 6,
        "upper_limit": 4296.6,
        "lower_limit": 3515.4,
    }


def test_unavailable_or_duplicated_quote_never_invented(monkeypatch):
    calls = _stub(
        monkeypatch,
        "\n".join([_quote(), _quote(), _quote("IM0"), 'var hq_str_nf_IC0="99";']),
    )
    assert fetch_quotes([]) == {}
    assert fetch_quotes(["XX0", "IF2700", "IF2713", "foo"]) == {}
    assert not calls
    assert set(fetch_quotes(["IF0", "IC0", "IM0"])) == {"IM0"}


@pytest.mark.parametrize(
    "changes",
    [
        {1: "3910"},
        {2: "0"},
        {3: "NaN"},
        {4: "-1"},
        {6: "inf"},
        {10: "4100"},
        {13: ""},
        {16: "3919"},
        {17: "1.2"},
        {26: "0"},
        {27: "-2"},
        {36: "2026-02-30"},
        {36: "2026-10-01"},
        {37: "12:00:00"},
        {37: "15:00:01"},
    ],
)
def test_bad_quote_only_affects_one_contract(monkeypatch, changes):
    _stub(monkeypatch, _quote(changes=changes) + "\n" + _quote("IH0"))
    assert set(fetch_quotes(["IH0", "IF0"])) == {"IH0"}


def test_empty_order_book_side_is_not_filled_in(monkeypatch):
    _stub(monkeypatch, _quote(changes={16: "0", 17: "0"}))
    quote = fetch_quotes(["IF0"])["IF0"]
    assert quote["bid"] == quote["bid_size"] == 0


@pytest.mark.parametrize(
    "symbol", ["IF0", "IH0", "IC0", "IM0", "IF2701", "IH2612", "IC2706", "IM2703"]
)
def test_completed_minute_close_boundaries_and_utc_conversion(monkeypatch, symbol):
    rows = [
        _minute("09:31:00", v=0),
        _minute("11:30:00"),
        _minute("13:01:00"),
        _minute("15:00:00"),
    ]
    calls = _stub(monkeypatch, rows)
    at = datetime.fromisoformat
    assert fetch_minutes(symbol, at("2026-12-18T09:30:59.999999+08:00")) == []
    assert len(fetch_minutes(symbol, at("2026-12-18T03:30:00Z"))) == 2
    assert len(fetch_minutes(symbol, at("2026-12-18T13:00:59+08:00"))) == 2
    bars = fetch_minutes(symbol, _NOW)
    assert len(bars) == 4
    assert bars[0]["volume"] == 0
    assert bars[-1] == {
        "time": "2026-12-18 15:00:00",
        "open": 3900.0,
        "high": 3903.4,
        "low": 3898.6,
        "close": 3902.2,
        "volume": 194,
        "oi": 115933,
    }
    assert calls[-1].endswith(f"getFewMinLine?symbol={symbol}&type=1")


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        "bad JSON",
        [{}],
        [None],
        [_minute("09:30:00")],
        [_minute("09:31:01")],
        [_minute("11:31:00")],
        [_minute("13:00:00")],
        [_minute("15:01:00")],
        [_minute(d="2026-12-12 10:10:00")],
        [_minute(d="2026-10-01 10:10:00")],
        [_minute(d="2026-12-18T01:31:00Z")],
        [_minute(), _minute()],
        [_minute("09:32:00"), _minute("09:31:00")],
        [_minute(o=0)],
        [_minute(h=1)],
        [_minute(l=9999)],
        [_minute(c="nan")],
        [_minute(v=True)],
        [_minute(p=-1)],
        [_minute(v="inf")],
        [_minute(v="0.2")],
    ],
)
def test_invalid_history_fails_closed(monkeypatch, payload):
    _stub(monkeypatch, payload)
    with pytest.raises(ValueError):
        fetch_minutes("IF0", _NOW)


def test_untrusted_symbol_and_naive_time_do_not_trigger_requests(monkeypatch):
    calls = _stub(monkeypatch, [])
    for symbol in ("IF0&type=15", "IC2713", "IH2700", "IM1", "AU0"):
        with pytest.raises(ValueError):
            fetch_minutes(symbol, _NOW)
    with pytest.raises(ValueError):
        fetch_minutes("IF0", _NOW.replace(tzinfo=None))
    assert not calls


def test_feed_http_errors_never_fall_back_to_synthetic_data(monkeypatch):
    _stub(monkeypatch, "", status=503)
    with pytest.raises(ValueError):
        fetch_quotes(["IF0"])
    with pytest.raises(ValueError):
        fetch_minutes("IF2701", _NOW)
