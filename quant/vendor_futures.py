"""Public CFFEX tables, with no JavaScript execution or inferred timestamps.

九期网 identifies its main contract explicitly and publishes OI and volume.
唯爱期货 provides the last trade and top of book for a specific month only.
The caller must still check quote age or the expected completed trading date.
"""

import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

import httpx

from .sessions import market_clock

_LIST = "https://www.9qihuo.com/hangqing?shichang=CFFEX"
_BOOK = "https://www.iweiai.com/hangqing/"
_ZONE = ZoneInfo("Asia/Shanghai")
_MONTH = r"I[FCHM][0-9]{2}(?:0[1-9]|1[0-2])"
_CODE = re.compile(rf"{_MONTH}|I[FCHM]0")
_HEAD = [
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


class _Page(HTMLParser):
    """Collect only visible cell and heading text. Require complete tables."""

    def __init__(self):
        super().__init__()
        self.tables = []
        self.headings = []
        self.rows = self.row = self.text = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.table_id = dict(attrs).get("id")
            self.rows = []
        elif tag == "tr" and self.rows is not None:
            self.row = []
        elif tag == "h1" or (self.row is not None and tag in ("td", "th")):
            self.text = []

    def handle_data(self, data):
        if self.text is not None:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "table" and self.rows is not None:
            self.tables.append((self.table_id, self.rows))
            self.rows = self.row = self.text = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = self.text = None
        elif tag in ("td", "th", "h1") and self.text is not None:
            value = "".join(self.text).strip()
            if tag == "h1":
                self.headings.append(value)
            elif self.row is not None:
                self.row.append(value)
            self.text = None


def _get(url):
    response = httpx.get(url, timeout=httpx.Timeout(4, connect=2)).raise_for_status()
    if len(response.content) > 1_000_000:
        raise ValueError("行情页面过大")
    page = _Page()
    page.feed(response.text)
    page.close()
    return page


def _stamp(text, contract, *, vendor_update=False):
    dt = datetime.fromisoformat(text)
    if dt.tzinfo or dt.microsecond or dt.isoformat(" ") != text:
        raise ValueError("行情日期格式错误")
    if dt > datetime.now(_ZONE).replace(tzinfo=None):
        raise ValueError("未来报价时间")
    opening = dt.replace(hour=9, minute=30, second=0, tzinfo=_ZONE)
    if (
        contract[2:] < dt.strftime("%y%m")
        or market_clock("CFFEX", opening)["state"] != "open"
    ):
        raise ValueError("非交易日或合约月份已过")
    # 九期网 may timestamp the final *publication* a few seconds after 15:00.
    lunch = time(11, 30, 25) if vendor_update else time(11, 30)
    end = time(15, 5) if vendor_update else time(15)
    if not (time(9, 30) <= dt.time() <= lunch or time(13) <= dt.time() <= end):
        raise ValueError("报价不在交易时间内")
    return dt


def _number(text):
    if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,8})?", text):
        raise ValueError("行情数值无效")
    return float(text)


def _lots(text):
    if not re.fullmatch(r"[0-9]{1,12}", text):
        raise ValueError("成交量或持仓量无效")
    return int(text)


def _prices(row, prefix=""):
    price, opening, high, low, upper, lower = [
        _number(row[k])
        for k in (
            "最新价",
            "开盘价",
            prefix + "最高价",
            prefix + "最低价",
            "涨停价",
            "跌停价",
        )
    ]
    if not (
        0 < lower < upper
        and lower <= low <= min(price, opening) <= max(price, opening) <= high <= upper
    ):
        raise ValueError("期货价格超出有效区间")
    return {
        "price": price,
        "open": opening,
        "high": high,
        "low": low,
        "upper_limit": upper,
        "lower_limit": lower,
    }


def _batch(symbols):
    wanted = dict.fromkeys(
        s for s in symbols if isinstance(s, str) and _CODE.fullmatch(s)
    )
    if not wanted:
        return {}
    try:
        page = _get(_LIST)
        (rows,) = [rows for name, rows in page.tables if name == "tblhangqinglist"]
    except (ValueError, httpx.HTTPError):
        return {}
    if not rows or rows[0] != _HEAD:
        return {}
    months, mains = defaultdict(list), defaultdict(list)
    for cells in rows[1:]:
        if len(cells) != len(_HEAD):
            continue
        match = re.search(rf"\(({_MONTH})\)$", cells[0])
        if not match:
            continue
        contract = match[1]
        months[contract].append(dict(zip(_HEAD, cells, strict=True)))
        if cells[-1] == "主力":
            mains[contract[:2] + "0"].append(contract)
    results = {}
    for symbol in wanted:
        try:
            (contract,) = mains[symbol] if len(symbol) == 3 else [symbol]
            (row,) = months[contract]
            stamp = row["更新时间"]
            _stamp(stamp, contract, vendor_update=True)
            results[symbol] = {
                "symbol": symbol,
                "contract": contract,
                "provider": "九期网",
                "url": _LIST,
                "time": stamp,
                "date": stamp[:10],
                "oi": _lots(row["最新持仓"]),
                "volume": _lots(row["成交量"]),
                **_prices(row),
            }
        except ValueError:
            continue
    return results


def fetch_closes(symbols: list[str]) -> dict[str, dict]:
    """One table request. Keep post-close updates with their actual vendor time."""
    return {s: q for s, q in _batch(symbols).items() if q["time"][11:] >= "15:00:00"}


def _quote(source):
    contract = source["contract"]
    url = _BOOK + contract
    try:
        page = _get(url)
        (heading,) = page.headings
        if not re.search(rf"[(（]{contract}[)）]", heading):
            return None
        (rows,) = [
            rows for _, rows in page.tables if rows and rows[0][:1] == ["更新时间"]
        ]
        row = {}
        for cells in rows:
            for label, value in zip(cells[::2], cells[1::2], strict=True):
                if label in row:
                    return None
                row[label] = value
        text = row["更新时间"]
        stamp = _stamp(text, contract)
        qty_time = datetime.fromisoformat(source["time"])
        if abs((qty_time - stamp).total_seconds()) > 25:
            return None
        prices = _prices(row, "当日")
        if any(source[k] != prices[k] for k in ("open", "upper_limit", "lower_limit")):
            return None
        if qty_time == stamp and source["price"] != prices["price"]:
            return None
        bid, ask = _number(row["买一价"]), _number(row["卖一价"])
        bid_size, ask_size = _lots(row["买一量"]), _lots(row["卖一量"])
        for level, size in ((bid, bid_size), (ask, ask_size)):
            if bool(level) != bool(size) or (
                level and not prices["lower_limit"] <= level <= prices["upper_limit"]
            ):
                return None
        if bid and ask and bid > ask:
            return None
        raw_previous = row.get("昨收盘价", "")
        previous = 0 if raw_previous in ("", "--", "—") else _number(raw_previous)
        settlement = _number(row["昨结算价"])
        if not (previous or settlement):
            return None
        return {
            **prices,
            "contract": contract,
            "time": text,
            "date": text[:10],
            "provider": "唯爱期货",
            "url": url,
            "bid": bid,
            "ask": ask,
            "bid_size": bid_size,
            "ask_size": ask_size,
            "prev_close": previous or settlement,
            "prev_close_basis": "close" if previous else "settlement",
            "prev_settlement": settlement,
            "oi": source["oi"],
            "volume": source["volume"],
            "quantity_time": source["time"],
            "quantity_provider": source["provider"],
        }
    except (KeyError, ValueError, httpx.HTTPError):
        return None


def fetch_quotes(symbols: list[str]) -> dict[str, dict]:
    """Fetch each distinct monthly book once. Omit ambiguous or mismatched rows."""
    batch = _batch(symbols)
    if not batch:
        return {}
    unique = {q["contract"]: q for q in batch.values()}
    with ThreadPoolExecutor(max_workers=4) as pool:
        quotes = dict(zip(unique, pool.map(_quote, unique.values()), strict=True))
    return {
        symbol: {**quote, "symbol": symbol}
        for symbol, source in batch.items()
        if (quote := quotes[source["contract"]])
    }
