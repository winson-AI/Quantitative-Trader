"""Offline provider payloads. All public fetch paths are exercised through HTTP mocks."""

import json

import httpx
import pytest

from quant.marketdata import fetch_bars

_DAYS = ["2024-01-02", "2024-01-03", "2024-01-04"]
_CN = {"market": "CN", "kind": "stock", "symbol": "600519.SS"}
_US = {"market": "US", "kind": "etf", "symbol": "SPY"}


def _reply(monkeypatch, *payloads):
    replies = iter(payloads)

    def get(self, url, **kwargs):
        body = next(replies)
        request = httpx.Request("GET", url)
        if isinstance(body, int):
            return httpx.Response(body, request=request)
        if isinstance(body, str):
            return httpx.Response(200, text=body, request=request)
        return httpx.Response(200, json=body, request=request)

    monkeypatch.setattr(httpx.Client, "get", get)


def _tencent_rows(code="sh600519"):
    rows = [[d, "9", "10", "11", "8", "100"] for d in _DAYS]
    return {"data": {code: {"qfqday": rows}}}


def _quote(price="10", day=_DAYS[-1]):
    fields = ["200", "SPY", "SPY.AM", price] + [""] * 26 + [f"{day} 16:00:00"]
    return f'v_usSPY="{"~".join(fields)}";'


def test_china_adjusted_bars_anchor_to_last_completed_raw_close(monkeypatch):
    adjusted = _tencent_rows()
    raw = {"data": {"sh600519": {"day": [[_DAYS[1], 19, 20, 22, 16, 100]]}}}
    _reply(monkeypatch, adjusted, raw, [{"day": _DAYS[1], "close": 20}])
    result = fetch_bars(_CN, through=_DAYS[1])
    assert result["verified"]
    assert "新浪财经" in result["verification"]
    assert result["bars"][-1] == {
        "date": _DAYS[1],
        "open": 19,
        "close": 20,
        "low": 16,
        "high": 22,
        "volume": 10000,
    }


@pytest.mark.parametrize(
    "column,bad",
    [(0, _DAYS[0]), (0, "2024-01-33"), (2, "nan"), (1, "inf"), (3, 5), (4, 0), (5, -1)],
)
def test_bad_primary_data_is_rejected(monkeypatch, column, bad):
    data = _tencent_rows()
    data["data"]["sh600519"]["qfqday"][1][column] = bad
    _reply(monkeypatch, data)
    with pytest.raises(ValueError):
        fetch_bars(_CN)


@pytest.mark.parametrize("reply", [503, "bad JSON", [{"day": _DAYS[0], "close": "8"}]])
def test_missing_or_misaligned_quote_does_not_claim_independent_check(
    monkeypatch, reply
):
    _reply(monkeypatch, _tencent_rows(), reply)
    result = fetch_bars(_CN)
    assert result["verified"]
    assert "单源" in result["verification"]


def test_same_day_price_disagreement_blocks_verification(monkeypatch):
    _reply(monkeypatch, _tencent_rows(), [{"day": _DAYS[-1], "close": "11"}])
    result = fetch_bars(_CN)
    assert not result["verified"]
    assert "不符" in result["verification"]


def test_zero_volume_security_cannot_pass_verification(monkeypatch):
    data = _tencent_rows()
    data["data"]["sh600519"]["qfqday"][-1][5] = "0"
    _reply(monkeypatch, data, [{"day": _DAYS[-1], "close": "10"}])
    result = fetch_bars(_CN)
    assert not result["verified"]
    assert "成交量为零" in result["verification"]


def test_us_history_is_local_time_and_dividend_adjusted(monkeypatch):
    data = {k: [12, 10, 8] for k in ("open", "close", "high", "low")}
    data["volume"] = [1, 2, 3]
    history = {
        "meta": {"symbol": "SPY", "currency": "USD"},
        "timestamp": [
            1704240000,
            1704326400,
            1704412800,
        ],  # UTC midnight, NY previous day
        "indicators": {"quote": [data], "adjclose": [{"adjclose": [8, 8, 8]}]},
    }
    _reply(
        monkeypatch,
        _quote(price="8"),
        {"chart": {"result": [history]}},
        {"data": {"usSPY.AM": {"day": [[_DAYS[1], 9, 10, 11, 8, 200]]}}},
    )
    result = fetch_bars(_US, through=_DAYS[1])
    assert result["verified"] and "腾讯财经" in result["verification"]
    assert [bar["date"] for bar in result["bars"]] == _DAYS[:2]
    assert [bar["close"] for bar in result["bars"]] == [10, 10]


def test_us_rate_limit_fallback_has_same_provider_label(monkeypatch):
    _reply(monkeypatch, _quote(), 429, _tencent_rows("usSPY.AM"))
    result = fetch_bars(_US)
    assert result["verified"] and "同源" in result["verification"]
    assert result["bars"][-1]["volume"] == 100


def test_fund_nav_uses_shanghai_date_and_handles_distributions(monkeypatch):
    rows = [
        {"x": 1704124800000, "y": 2.0},
        {"x": 1704211200000, "y": 1.1, "unitMoney": "分红", "equityReturn": 10},
    ]
    text = f'var fS_code="110022";var Data_netWorthTrend = {json.dumps(rows)};'
    _reply(monkeypatch, text, 'var hq_str_f_110022="A,1.100,2,1,2024-01-03";')
    result = fetch_bars({"market": "CN", "kind": "fund", "symbol": "110022"})
    assert "新浪财经" in result["verification"]
    assert [bar["close"] for bar in result["bars"]] == [1.0, 1.1]
    assert all(
        bar["volume"] == 0 and bar["open"] == bar["close"] for bar in result["bars"]
    )


def test_futures_use_close_and_identify_same_source(monkeypatch):
    bars = [
        {"d": d, "o": 12, "h": 13, "l": 10, "c": 11, "v": 55, "s": 0} for d in _DAYS
    ]
    fields = ["12", "13", "10", "11"] + ["0"] * 32 + [_DAYS[-1]]
    _reply(monkeypatch, bars, f'var hq_str_nf_IF0="{",".join(fields)}";')
    result = fetch_bars({"market": "CFFEX", "kind": "future", "symbol": "IF0"})
    assert result["verified"] and "同源" in result["verification"]
    assert result["bars"][-1]["close"] == 11


@pytest.mark.parametrize("price,verified", [(10.0, True), (10.3, False)])
def test_cn_outage_uses_new_sina_bars_with_factors_and_tencent_check(
    monkeypatch, price, verified
):
    raw = [
        {
            "day": d,
            "open": "10",
            "high": "11",
            "low": "9",
            "close": "10",
            "volume": "100",
        }
        for d in _DAYS
    ]
    factors = {
        "total": 3,
        "data": [
            {"d": _DAYS[-1], "f": "1"},
            {"d": _DAYS[1], "f": "1.1"},
            {"d": "1900-01-01", "f": "2.2"},
        ],
    }
    fields = ["1", "demo", "600519", str(price)] + [""] * 26 + ["20240103150100"]
    _reply(
        monkeypatch,
        501,
        raw,
        "var sh600519qfq=" + json.dumps(factors) + "; /* ignored */",
        'v_sh600519="' + "~".join(fields) + '";',
    )
    data = fetch_bars(_CN, through=_DAYS[1])
    assert data["source"] == "新浪财经" and data["verified"] == verified
    assert [b["close"] for b in data["bars"]] == [5, 10]


def test_sina_etf_cash_dividends_and_unknown_split(monkeypatch):
    raw = [
        {
            "day": d,
            "open": "10",
            "high": "11",
            "low": "9",
            "close": "10",
            "volume": "100",
        }
        for d in _DAYS
    ]
    factors = {
        "total": 2,
        "data": [
            {"d": _DAYS[1], "f": "1", "u": "0", "s": "1"},
            {"d": "1900-01-01", "f": "1", "u": "0.123", "s": "1"},
        ],
    }
    asset = dict(_CN, kind="etf", symbol="510300.SS")
    _reply(monkeypatch, 501, raw, "var sh510300qfq=" + json.dumps(factors), 503)
    data = fetch_bars(asset)
    assert data["bars"][0]["close"] == 9.877
    assert "单源" in data["verification"]
    factors["data"][1]["s"] = "2"
    _reply(monkeypatch, 501, raw, "var sh510300qfq=" + json.dumps(factors))
    with pytest.raises(ValueError):
        fetch_bars(asset)
