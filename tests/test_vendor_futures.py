"""Offline checks for CFFEX contract identity and timestamped vendor data."""

from datetime import datetime
from unittest.mock import Mock

import httpx
import pytest

from quant import vendor_futures as vendor

LIST = "https://www.9qihuo.com/hangqing?shichang=CFFEX"
DETAIL = "https://www.iweiai.com/hangqing/IH2703"
HEADER = [
    "合约",
    "最新价",
    "涨跌",
    "涨跌幅",
    "开盘价",
    "最高价",
    "最低价",
    "昨收价",
    "涨停价",
    "跌停价",
    "最新持仓",
    "成交量",
    "更新时间",
    "说明",
]
MONTH = [
    "上证50指数2703(<b>IH2703</b>)",
    "<span>2726.4</span>",
    "14.8",
    "0.5%",
    "2711.6",
    "2727.2",
    "2708",
    "2707.6",
    "2978.2",
    "2437",
    "55724",
    "23791",
    "2026-12-18 15:00:08",
    "主力",
]
DEPTH = [
    ["更新时间", "2026-12-18 14:59:59", "最新价", "2726.4"],
    ["开盘价", "2711.6", "收盘价", "2726.4"],
    ["当日最高价", "2727.2", "当日最低价", "2708"],
    ["涨停价", "2978.2", "跌停价", "2437"],
    ["昨结算价", "2707.6", "昨收盘价", "2708.8"],
    ["买一价", "2726.4", "卖一价", "2727"],
    ["买一量", "3", "卖一量", "2"],
]


def cells(row):
    return "<tr>" + "".join(f"<td>{v}</td>" for v in row) + "</tr>"


def listing(*rows):
    return (
        '<table id="tblhangqinglist">'
        + cells(HEADER)
        + "</tr>"
        + "".join(cells(row) for row in rows)
        + "</table>"
    )


BOOK = (
    "<h1>上证2703 (IH2703）期货最新实时行情</h1><table>"
    + "".join(map(cells, DEPTH))
    + "</table>"
)


@pytest.fixture
def pages(monkeypatch):
    # Keep recorded dates deterministic regardless of the host's clock.
    clock = Mock(wraps=datetime)
    clock.now.return_value = datetime.fromisoformat("2026-12-18T15:05:00+08:00")
    monkeypatch.setattr(vendor, "datetime", clock)
    data = {LIST: listing(MONTH), DETAIL: BOOK}

    def fetch(url, **kw):
        body = data[url]
        req = httpx.Request("GET", url)
        if isinstance(body, int):
            return httpx.Response(body, request=req)
        return httpx.Response(200, text=body, request=req)

    monkeypatch.setattr(httpx, "get", Mock(side_effect=fetch))
    return data


def test_explicit_main_marker_and_monthly_results_in_one_request(pages):
    other = MONTH.copy()
    other[0], other[10], other[13] = "上证50指数2701(<b>IH2701</b>)", "60000", ""
    pages[LIST] = listing(other, MONTH)
    result = vendor.fetch_closes(["IH0", "IH2703", "IH2701", "IF0", "IH2612"])
    httpx.get.assert_called_once()
    assert set(result) == {"IH0", "IH2703", "IH2701"}
    assert result["IH0"] == result["IH2703"] | {"symbol": "IH0"}
    main = result["IH0"]
    assert main["contract"] == "IH2703" and main["provider"] == "九期网"
    assert main["time"] == "2026-12-18 15:00:08" and main["date"] == "2026-12-18"
    assert [main[k] for k in ("price", "open", "high", "low", "oi", "volume")] == [
        2726.4,
        2711.6,
        2727.2,
        2708,
        55724,
        23791,
    ]
    assert result["IH2701"]["oi"] == 60000


def test_depth_keeps_trade_time_and_quantity_timestamp_distinct(pages):
    quotes = vendor.fetch_quotes(["IH0", "IH2703", "IH0", "IF0"])
    assert [c.args[0] for c in httpx.get.call_args_list] == [LIST, DETAIL]
    assert quotes["IH0"] == quotes["IH2703"] | {"symbol": "IH0"}
    q = quotes["IH0"]
    assert q["provider"] == "唯爱期货" and q["quantity_provider"] == "九期网"
    assert (
        q["time"] == "2026-12-18 14:59:59"
        and q["quantity_time"] == "2026-12-18 15:00:08"
    )
    assert q["price"] == q["bid"] == 2726.4 and q["ask"] == 2727
    assert q["bid_size"] == 3 and q["ask_size"] == 2
    assert q["volume"] == 23791 and q["oi"] == 55724
    assert q["prev_close"] == 2708.8 and q["prev_close_basis"] == "close"
    assert q["prev_settlement"] == 2707.6


def test_intraday_quote_is_never_a_close_and_previous_settlement_is_labelled(pages):
    pages[LIST] = pages[LIST].replace("15:00:08", "10:00:12")
    pages[DETAIL] = BOOK.replace("14:59:59", "10:00:13").replace("2708.8", "--")
    assert not vendor.fetch_closes(["IH0"])
    q = vendor.fetch_quotes(["IH0"])["IH0"]
    assert q["prev_close"] == 2707.6 and q["prev_close_basis"] == "settlement"
    assert q["time"] == "2026-12-18 10:00:13"


def test_no_inferred_mapping_on_missing_or_conflicting_markers(pages):
    pages[LIST] = listing(MONTH).replace("主力", "")
    assert set(vendor.fetch_closes(["IH0", "IH2703"])) == {"IH2703"}
    other = MONTH.copy()
    other[0] = "上证50指数2701(IH2701)"
    pages[LIST] = listing(MONTH, other)
    assert set(vendor.fetch_closes(["IH0", "IH2703", "IH2701"])) == {"IH2703", "IH2701"}
    pages[LIST] = listing(MONTH, MONTH)
    assert not vendor.fetch_quotes(["IH0", "IH2703"])


@pytest.mark.parametrize(
    "old,new",
    [
        ("最新持仓", "成交额"),
        ("2726.4", "2800"),
        ("23791", "-1"),
        ("55724", "5.3"),
        ("2711.6", "nan"),
        ("2026-12-18", "2026-12-13"),
        ("2026-12-18", "2026-12-21"),
        ("15:00:08", "15:00"),
        ("15:00:08", "22:15:00"),
        ("</table>", ""),
    ],
)
def test_schema_changes_invalid_ohlc_and_dates_fail_closed(pages, old, new):
    pages[LIST] = pages[LIST].replace(old, new)
    assert not vendor.fetch_closes(["IH0", "IH2703"])


@pytest.mark.parametrize(
    "old,new",
    [
        ("IH2703", "IH2706"),
        ("2711.6", "2712.6"),
        ("14:59:59", "14:59:42"),
        ("2026-12-18", "2026-12-17"),
        ("14:59:59", "15:00:08"),
        (">2727<", ">2726<"),
        (">3<", ">0<"),
        ("卖一量", "买一量"),
        ("2727.2", "2725.4"),
        ("2978.2", "2988.2"),
    ],
)
def test_month_skew_depth_and_limit_conflicts_reject_quote(pages, old, new):
    pages[DETAIL] = BOOK.replace(old, new)
    assert not vendor.fetch_quotes(["IH0"])


def test_same_second_price_conflict_is_unusable(pages):
    pages[LIST] = (
        pages[LIST].replace("15:00:08", "14:59:59").replace("2726.4", "2726.6")
    )
    assert not vendor.fetch_quotes(["IH2703"])


def test_unavailable_pages_and_unsupported_inputs(pages):
    assert not vendor.fetch_quotes(["IH", "https://example.invalid", "IF2713", "hi"])
    httpx.get.assert_not_called()
    pages[DETAIL] = 503
    assert not vendor.fetch_quotes(["IH0"])
    pages[LIST] = 429
    assert not vendor.fetch_closes(["IH0"])
