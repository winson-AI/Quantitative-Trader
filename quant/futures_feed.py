"""Read-only Sina CFFEX index snapshots and one-minute history.

Beijing wall times. The minute service labels bars by their closing time.
No stitching, padding, quote-age assessment or claim of exchange-grade data.
"""

import re
from datetime import date, datetime, time
from functools import lru_cache
from math import isfinite
from zoneinfo import ZoneInfo

import httpx

from .sessions import market_clock

_ZONE = ZoneInfo("Asia/Shanghai")
_SYMBOL = re.compile(r"I[FHCM](?:0|[0-9]{2}(?:0[1-9]|1[0-2]))")
_QUOTE = re.compile(r'var hq_str_nf_([A-Z0-9]+)="([^"]*)";?')
_MINUTES = "https://stock2.finance.sina.com.cn/futures/api/json.php/InnerFuturesNewService.getFewMinLine"
_HEADERS = {"Referer": "https://finance.sina.com.cn/", "User-Agent": "Mozilla/5.0"}


def _get(url: str) -> httpx.Response:
    try:
        return httpx.get(
            url, headers=_HEADERS, timeout=httpx.Timeout(4, connect=2)
        ).raise_for_status()
    except httpx.HTTPError as exc:
        raise ValueError("新浪股指期货行情暂时无法连接") from exc


@lru_cache(maxsize=32)
def _trading_day(day: date) -> bool:
    opening = datetime.combine(day, time(9, 30), _ZONE)
    return market_clock("CFFEX", opening)["state"] == "open"


def _timestamp(text: str, *, minute=False) -> datetime:
    stamp = datetime.fromisoformat(text)
    if stamp.tzinfo or stamp.microsecond or stamp.isoformat(" ") != text:
        raise ValueError("期货行情时间格式错误")
    morning, afternoon = (
        (time(9, 31), time(13, 1)) if minute else (time(9, 30), time(13))
    )
    wall = stamp.time()
    if (
        (minute and stamp.second)
        or not _trading_day(stamp.date())
        or not (morning <= wall <= time(11, 30) or afternoon <= wall <= time(15))
    ):
        raise ValueError("期货行情时间不在常规交易时段内")
    return stamp.replace(tzinfo=_ZONE)


def _number(raw, *, allow_zero=False) -> float:
    value = float(raw)
    if (
        isinstance(raw, bool)
        or not isfinite(value)
        or value < 0
        or (not value and not allow_zero)
    ):
        raise ValueError("期货行情数值无效")
    return value


def _lots(raw) -> int:
    value = _number(raw, allow_zero=True)
    if not value.is_integer():
        raise ValueError("期货手数须为整数")
    return int(value)


def _ohlc(op, hi, lo, last, *, name="close"):
    opening, high, low, price = map(_number, (op, hi, lo, last))
    if not (low <= opening <= high and low <= price <= high):
        raise ValueError("期货价格超出高低价范围")
    return {"open": opening, "high": high, "low": low, name: price}


def _snapshot(symbol, fields):
    # Sina's CFFEX positions differ from its commodity-futures schema.
    # Position 13 is the previous close. Position 14 is previous settlement.
    stamp = fields[36] + " " + fields[37]
    _timestamp(stamp)
    prices = _ohlc(*fields[:4], name="price")
    lower, upper = _number(fields[10]), _number(fields[9])
    bid, ask = (_number(fields[i], allow_zero=True) for i in (16, 26))
    bid_size, ask_size = _lots(fields[17]), _lots(fields[27])
    if not (lower < upper and lower <= prices["low"] <= prices["high"] <= upper):
        raise ValueError("期货价格超出涨跌停范围")
    for side, size in ((bid, bid_size), (ask, ask_size)):
        if bool(side) != bool(size) or (side and not lower <= side <= upper):
            raise ValueError("期货盘口数据无效")
    if bid and ask and bid > ask:
        raise ValueError("期货买卖报价倒挂")
    return {
        "symbol": symbol,
        "time": stamp,
        **prices,
        "prev_close": _number(fields[13]),
        "volume": _lots(fields[4]),
        "oi": _lots(fields[6]),
        "bid": bid,
        "ask": ask,
        "bid_size": bid_size,
        "ask_size": ask_size,
        "lower_limit": lower,
        "upper_limit": upper,
    }


def fetch_quotes(symbols: list[str]) -> dict[str, dict]:
    """One batched request. Missing, malformed or ambiguous symbols are omitted."""
    requested = dict.fromkeys(
        s for s in symbols if isinstance(s, str) and _SYMBOL.fullmatch(s)
    )
    if not requested:
        return {}
    url = "https://hq.sinajs.cn/list=" + ",".join("nf_" + s for s in requested)
    text = _get(url).content.decode("gb18030", errors="replace")
    quotes = {}
    seen = set()
    for line in text.splitlines():
        match = _QUOTE.fullmatch(line.strip())
        if not match or match[1] not in requested:
            continue
        symbol = match[1]
        if symbol in seen:
            quotes.pop(symbol, None)
            continue
        seen.add(symbol)
        try:
            quotes[symbol] = _snapshot(symbol, match[2].split(","))
        except (IndexError, ValueError, OverflowError):
            continue
    return quotes


def fetch_minutes(symbol: str, now: datetime) -> list[dict]:
    """Return completed close-labelled minutes, strictly ordered and unfilled."""
    if not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol):
        raise ValueError("股指期货代码须为 IF、IH、IC 或 IM 加 0 或年月 YYMM")
    if now.utcoffset() is None:
        raise ValueError("当前时间缺少时区")
    cutoff = now.astimezone(_ZONE)
    response = _get(f"{_MINUTES}?symbol={symbol}&type=1")
    try:
        rows = response.json()
        if not isinstance(rows, list) or not rows:
            raise ValueError("无可用分钟行情")
        bars = []
        previous = None
        for row in rows:
            stamp = _timestamp(row["d"], minute=True)
            if previous is not None and stamp <= previous:
                raise ValueError("分钟行情乱序或重复")
            previous = stamp
            if stamp > cutoff:
                continue
            bars.append(
                {
                    "time": row["d"],
                    **_ohlc(row["o"], row["h"], row["l"], row["c"]),
                    "volume": _lots(row["v"]),
                    "oi": _lots(row["p"]),
                }
            )
        return bars
    except (TypeError, ValueError, KeyError, OverflowError) as exc:
        raise ValueError("新浪未返回有效的股指期货分钟行情") from exc
