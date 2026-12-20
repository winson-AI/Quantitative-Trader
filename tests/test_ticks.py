import json
from datetime import UTC, datetime

import pytest

from quant.ticks import MAX_BYTES, MAX_RECORDS, summarize_ticks

_NOW = datetime(2026, 12, 19, 12, tzinfo=UTC)
_US = {"market": "US", "kind": "stock", "symbol": "AAPL"}
_CN = {"market": "CN", "kind": "etf", "symbol": "510300.SS"}
_IF = {"market": "CFFEX", "kind": "future", "symbol": "IF0"}


def _sample(a="2026-12-18 09:30", b="2026-12-18 09:31", prices=(100, 102)):
    return f"timestamp,price\n{a},{prices[0]}\n{b},{prices[1]}\n"


def test_chinese_clipboard_and_timezone_conversion():
    result = summarize_ticks(
        "\ufeff证券代码\t成交时间\t成交价\t成交量\r\n"
        "sh510300\t2026-12-18T01:30:00.125Z\t100\t0\r\n"
        "510300.SH\t2026/12/18 11:30:00\t99.05\t500\r\n"
        "510300\t2026-12-18 13:00:00+0800\t102.55\t1000\r\n"
        "510300.SS\t2026-12-18 15:00:00+08:00\t101\t1500\r\n",
        _CN,
        _NOW,
    )
    assert (result["count"], result["days"]) == (4, 1)
    assert result["start"] == "2026-12-18T09:30:00.125000+08:00"
    assert result["end"] == "2026-12-18T15:00:00+08:00"
    assert result["last_date"] == "2026-12-18"
    assert (result["adverse_pct"], result["favorable_pct"]) == (0.95, 2.55)
    assert (result["stop_loss"], result["take_profit"]) == (1, 2.6)
    assert any("样本" in s for s in result["notes"])


def test_session_medians_ignore_overnight_gaps_and_outlier_day():
    result = summarize_ticks(
        "datetime,last_price,ticker\n"
        "2026-12-16 09:30,100,aapl\n"
        "2026-12-16 10:30,98,AAPL.US\n"
        "2026-12-16 10:30,105,US.AAPL\n"
        "2026-12-17 09:30,50,AAPL\n"
        "2026-12-17 10:30,49.5,AAPL\n"
        "2026-12-17 15:30,52,AAPL\n"
        "2026-12-18 09:30,200,AAPL\n"
        "2026-12-18 10:30,50,AAPL\n"
        "2026-12-18 16:00,400,AAPL\n",
        _US,
        _NOW,
    )
    assert (result["days"], result["count"]) == (3, 9)
    assert (result["adverse_pct"], result["favorable_pct"]) == (2, 5)
    assert (result["stop_loss"], result["take_profit"]) == (2, 5)


def test_us_dst_and_half_day_close():
    result = summarize_ticks(
        _sample("2026-06-18 13:30:00 UTC", "2026-06-18T20:00Z"), _US, _NOW
    )
    assert result["start"] == "2026-06-18T09:30:00-04:00"
    assert result["end"] == "2026-06-18T16:00:00-04:00"
    result = summarize_ticks(
        _sample("2026-11-27 09:30", "2026-11-27T18:00:00Z"), _US, _NOW
    )
    assert result["end"] == "2026-11-27T13:00:00-05:00"


@pytest.mark.parametrize("price,bound", [(100.001, 0.1), (200, 50.0), (98.35, 1.7)])
def test_one_direction_fallback_and_clipping(price, bound):
    result = summarize_ticks(_sample(prices=(100, price)), _IF, _NOW)
    assert result["stop_loss"] == result["take_profit"] == bound
    notes = "".join(result["notes"])
    assert "中位数为零" in notes and "未含代码列" in notes


@pytest.mark.parametrize(
    "asset,a,b",
    [
        (_CN, "2026-12-18 09:25", "2026-12-18 09:30"),
        (_IF, "2026-12-18 11:30", "2026-12-18 11:30:00.001"),
        (_CN, "2026-12-18 12:59", "2026-12-18 13:00"),
        (_CN, "2026-12-18 14:00", "2026-12-18 15:00:01"),
        (_CN, "2026-10-01 10:00", "2026-10-01 10:01"),
        (_US, "2026-11-27 12:59", "2026-11-27 13:00:01"),
        (_US, "2026-07-03 10:00", "2026-07-03 10:01"),
        (_US, "2026-12-12 10:00", "2026-12-12 10:01"),
        (_US, "2026-12-18 16:00", "2026-12-18 16:00:00.000001"),
        (_US, "2026-12-21 10:00", "2026-12-21 10:01"),
        (_US, "2026-02-30T14:30:00Z", "2026-02-30T14:31:00Z"),
        (_US, "2026-12-18 10:00", "2026-12-18 14:45Z"),
        (_US, "2026-12-18 10:00", "2026-12-18 15:00Z"),
        (_US, "2026-12-17 10:00", "2026-12-18 10:00"),
    ],
)
def test_session_and_time_validation(asset, a, b):
    with pytest.raises(ValueError):
        summarize_ticks(_sample(a, b), asset, _NOW)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "price\n1\n2",
        "time,price",
        "time,price,成交价\n",
        "timestamp,price\n2026-12-18 09:30,102\n",
        "timestamp,price\n2026-12-18 09:30,102,1\n",
        'timestamp,price\n"2026-12-18 09:30,1\n',
        _sample(prices=(100, 100)),
        _sample(prices=(0, 1)),
        _sample(prices=("NaN", 1)),
        _sample(prices=(1, "-2")),
        _sample(prices=("Inf", 1)),
        _sample(prices=("1e999", 1)),
    ],
)
def test_invalid_csv_and_bad_prices_fail(text):
    with pytest.raises(ValueError):
        summarize_ticks(text, _US, _NOW)


@pytest.mark.parametrize(
    "volume,symbol",
    [
        ("-1", "510300"),
        ("nan", "510300"),
        ("", "510300"),
        ("1", "510300.SZ"),
        ("1", ""),
        ("1", "600519"),
    ],
)
def test_optional_fields_must_match_when_supplied(volume, symbol):
    text = (
        "symbol,timestamp,volume,price\n"
        "510300,2026-12-18 09:30,1,3\n"
        f"{symbol},2026-12-18 09:31,{volume},4\n"
    )
    with pytest.raises(ValueError):
        summarize_ticks(text, _CN, _NOW)


def test_invalid_instrument_and_missing_timezone():
    with pytest.raises(ValueError, match="场外基金"):
        summarize_ticks(_sample(), {**_CN, "kind": "fund", "symbol": "110022"}, _NOW)
    with pytest.raises(ValueError, match="时区"):
        summarize_ticks(_sample(), _CN, _NOW.replace(tzinfo=None))


def test_size_limits_use_bytes_and_records():
    with pytest.raises(ValueError, match="5 MiB"):
        summarize_ticks("量" * (MAX_BYTES // 3 + 1), _US, _NOW)
    text = _sample() + "2026-12-18 09:32,104\n" * (MAX_RECORDS - 2)
    assert summarize_ticks(text, _US, _NOW)["count"] == MAX_RECORDS
    with pytest.raises(ValueError, match="100000"):
        summarize_ticks(text + "2026-12-18 09:33,105\n", _US, _NOW)


def test_no_raw_tick_values_in_messages_or_logs(caplog):
    text = (
        "timestamp,price,comment\n"
        "2026-12-18 09:30,153.71,LOCAL_ONLY\n"
        "2026-12-18 09:31,154.02,LOCAL_ONLY\n"
    )
    payload = json.dumps(summarize_ticks(text, _US, _NOW))
    with pytest.raises(ValueError) as error:
        summarize_ticks(text.replace("153.71", "LOCAL_ONLY"), _US, _NOW)
    for output in (caplog.text, payload, str(error.value)):
        assert "LOCAL_ONLY" not in output and "153.71" not in output
