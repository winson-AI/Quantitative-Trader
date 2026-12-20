"""Independent Eastmoney CFFEX observations for explicit index-futures months.

Eastmoney's IFM/IHM etc. need not track the same expiry as Sina's IF0/IH0.
Only compare a continuous quote to a unique, independently identified month.
All exposed wall-clock strings are in Asia/Shanghai.
"""

import re
from datetime import datetime, time
from time import sleep

import httpx

from .futures_feed import _ZONE, _lots, _number, _ohlc, _timestamp

_DATED = re.compile(r"I[FHCM][0-9]{2}(?:0[1-9]|1[0-2])")
_QUOTES = "https://futsseapi.eastmoney.com/list/220?orderBy=dm&sort=asc&pageIndex=0&pageSize=100"
_TRENDS = "https://push2his.eastmoney.com/api/qt/stock/trends2/get"
_FIELDS = "fields1=f1,f2,f3,f4,f5,f6,f7,f8&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64"
_BAD_ROW = (ValueError, TypeError, KeyError, IndexError, OverflowError, OSError)


def _get(url, symbol=None):
    ref = (
        f"https://quote.eastmoney.com/qihuo/{symbol}.html"
        if symbol
        else "https://qhweb.eastmoney.com/quote/cffex"
    )
    headers = {"User-Agent": "Mozilla/5.0", "Referer": ref}
    try:
        try:
            response = httpx.get(
                url, headers=headers, timeout=httpx.Timeout(4, connect=2)
            )
        except httpx.RemoteProtocolError:
            # The public historical quote service occasionally drops a connection.
            sleep(0.35)
            response = httpx.get(
                url, headers=headers, timeout=httpx.Timeout(4, connect=2)
            )
        return response.raise_for_status().json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ValueError("东方财富行情服务暂时不可用") from exc


def _require_contract(symbol):
    if not isinstance(symbol, str) or not _DATED.fullmatch(symbol):
        raise ValueError("东方财富核验须指定股指期货合约月份")


def _identity(row, symbol):
    if row["sc"] != 220 or row["dm"] != symbol or row["uid"] != "CFFEX|" + symbol:
        raise ValueError("东方财富合约标识不匹配")


def _datetime(raw):
    return datetime.fromtimestamp(_lots(raw), _ZONE)


def _stamp(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _quote(row):
    symbol = row["dm"]
    _require_contract(symbol)
    _identity(row, symbol)
    update, opening, close = map(_datetime, (row["utime"], row["kpsj"], row["spsj"]))
    if not (
        opening.date() == update.date() == close.date()
        and opening.time() == time(9, 30)
        and close.time() == time(15)
    ):
        raise ValueError("交易时段与合约日期不符")
    # A settlement update can be published after 15:00. The packet then
    # describes the completed session, not a new out-of-hours trade.
    stamp = _stamp(min(update, close))
    _timestamp(stamp)
    prices = _ohlc(row["o"], row["h"], row["l"], row["p"], name="price")
    lower, upper = _number(row["dt"]), _number(row["zt"])
    if not (lower < upper and lower <= prices["low"] <= prices["high"] <= upper):
        raise ValueError("价格超出涨跌停范围")
    bid, ask = (_number(row[k], allow_zero=True) for k in ("mrj", "mcj"))
    bid_size, ask_size = _lots(row["mrl"]), _lots(row["mcl"])
    for price, size in ((bid, bid_size), (ask, ask_size)):
        if bool(price) != bool(size) or (price and not lower <= price <= upper):
            raise ValueError("盘口数据异常")
    if bid and ask and bid > ask:
        raise ValueError("买卖报价倒挂")
    return {
        "symbol": symbol,
        "time": stamp,
        "provider_time": _stamp(update),
        **prices,
        "prev_close": _number(row["qrspj"]),
        "volume": _lots(row["vol"]),
        "oi": _lots(row["ccl"]),
        "bid": bid,
        "ask": ask,
        "bid_size": bid_size,
        "ask_size": ask_size,
        "upper_limit": upper,
        "lower_limit": lower,
    }


def fetch_universe() -> dict[str, dict]:
    """Fetch all currently listed CFFEX equity index months in one request."""
    payload = _get(_QUOTES)
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("list"), list)
        or payload.get("total") != len(payload["list"])
    ):
        raise ValueError("东方财富合约列表不完整")
    result, seen = {}, set()
    for row in payload["list"]:
        if not isinstance(row, dict) or not isinstance(row.get("dm"), str):
            continue
        symbol = row["dm"]
        if symbol in seen:
            result.pop(symbol, None)
            continue
        seen.add(symbol)
        try:
            result[symbol] = _quote(row)
        except _BAD_ROW:
            continue
    if not result:
        raise ValueError("东方财富未返回有效的股指期货月份报价")
    return result


def fetch_quotes(symbols: list[str]) -> dict[str, dict]:
    requested = {s for s in symbols if isinstance(s, str) and _DATED.fullmatch(s)}
    if not requested:
        return {}
    return {s: q for s, q in fetch_universe().items() if s in requested}


def matching_contract(symbol: str, primary: dict, universe: dict) -> str | None:
    """Match a single day's quote, without using the disputed last price.

    Never project this mapping onto another session or a roll boundary.
    """
    if (
        not primary
        or not re.fullmatch(r"I[FHCM]0", symbol)
        or primary.get("symbol") != symbol
    ):
        return None
    keys = ("open", "high", "low", "prev_close", "volume", "oi")
    if not primary.get("time") or not all(primary.get(k) for k in keys):
        return None
    matches = [
        code
        for code, q in universe.items()
        if _DATED.fullmatch(code)
        and code.startswith(symbol[:2])
        and q.get("symbol") == code
        and q.get("time", "")[:10] == primary["time"][:10]
        and all(q.get(k) == primary[k] for k in keys)
    ]
    return matches[0] if len(matches) == 1 else None


def fetch_last_trade(symbol: str) -> dict:
    """Most recent transaction summary, distinct from the quote update time."""
    _require_contract(symbol)
    data = _get(f"https://futsseapi.eastmoney.com/static/220_{symbol}_mx/1", symbol)
    try:
        (row,) = data["mx"]
        _identity(row, symbol)
        stamp = _stamp(_datetime(row["utime"]))
        _timestamp(stamp)
        volume = _lots(row["vol"])
        if not volume:
            raise ValueError("无成交量")
        return {
            "symbol": symbol,
            "time": stamp,
            "price": _number(row["p"]),
            "volume": volume,
        }
    except _BAD_ROW as exc:
        raise ValueError("东方财富未返回有效的末笔成交") from exc


def fetch_rows(symbol: str, now: datetime) -> list[dict]:
    """Up to five days of HLC, volume and OI. Missing historical open is None."""
    _require_contract(symbol)
    if now.utcoffset() is None:
        raise ValueError("当前时间缺少时区")
    cutoff = now.astimezone(_ZONE)
    payload = _get(f"{_TRENDS}?secid=220.{symbol}&{_FIELDS}&ndays=5", symbol)
    try:
        data = payload["data"]
        if payload["rc"] != 0 or data["market"] != 220 or data["code"] != symbol:
            raise ValueError("合约标识不匹配")
        if not isinstance(data["trends"], list) or not data["trends"]:
            raise ValueError("无分时行情")
        bars = []
        previous = None
        auction_print = None
        for raw in data["trends"]:
            if not isinstance(raw, str):
                raise TypeError("分时记录无效")
            values = raw.split(",")
            text = values[0] + ":00"
            auction = text.endswith(" 09:30:00")
            stamp = _timestamp(text, minute=not auction)
            if previous and stamp <= previous:
                raise ValueError("分钟线重复或倒序")
            previous = stamp
            if stamp > cutoff:
                continue
            volume = _lots(values[5])
            if auction and not volume:
                continue
            # f52 can be zero on older days. f59 is open interest, not
            # cumulative volume (f61). Never infer OHLC or OI from other bars.
            opening = _number(values[1], allow_zero=True) or None
            close, high, low = map(_number, values[2:5])
            if not low <= close <= high or (
                opening is not None and not low <= opening <= high
            ):
                raise ValueError("价格超出分钟高低价范围")
            # The feed separates the opening auction. The first one-minute
            # bucket must include that print when checked against daily totals.
            if auction:
                auction_print = (stamp.date(), opening, high, low, volume)
                continue
            if (
                stamp.time() == time(9, 31)
                and auction_print
                and auction_print[0] == stamp.date()
            ):
                _, opening, auction_high, auction_low, auction_volume = auction_print
                high, low = max(high, auction_high), min(low, auction_low)
                volume += auction_volume
                if volume != _lots(values[10]):
                    raise ValueError("开盘集合竞价与首分钟累计成交量不一致")
            bars.append(
                {
                    "time": text,
                    "open": opening,
                    "high": high,
                    "low": low,
                    "close": close,
                    "volume": volume,
                    "oi": _lots(values[8]),
                }
            )
        return bars
    except _BAD_ROW as exc:
        raise ValueError("东方财富未返回有效的股指期货分钟行情") from exc


def fetch_minutes(symbol: str, now: datetime) -> list[dict]:
    """Only completed, fully observed OHLCV + OI rows; no price imputation."""
    return [r for r in fetch_rows(symbol, now) if r["open"] is not None]
