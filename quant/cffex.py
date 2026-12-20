"""Read-only official CFFEX daily close records, never settlement substitutes."""

import re
from datetime import date
from xml.etree.ElementTree import ParseError

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from .futures_feed import _get, _lots, _ohlc

MONTH = re.compile(r"I[FHCM][0-9]{2}(?:0[1-9]|1[0-2])")
DAILY = "https://stock2.finance.sina.com.cn/futures/api/json.php/InnerFuturesNewService.getDailyKLine"


def url(day):
    value = date.fromisoformat(day)
    return f"http://www.cffex.com.cn/sj/hqsj/rtj/{value:%Y%m/%d}/index.xml"


def parse(content, day):
    """The public daily XML includes options, totals and several futures families."""
    if len(content) > 4_000_000:
        raise ValueError("日统计文件过大")
    stamp = date.fromisoformat(day).strftime("%Y%m%d")
    try:
        root = ElementTree.fromstring(content, forbid_dtd=True)
        if root.tag != "dailydatas":
            raise ValueError("中金所日统计格式改变")
        contracts = {}
        for node in root.findall("dailydata"):
            code = (node.findtext("instrumentid") or "").strip()
            if not MONTH.fullmatch(code):
                continue
            get = node.findtext
            if (
                get("tradingday") != stamp
                or get("productid") != code[:2]
                or code in contracts
            ):
                raise ValueError("交易日或合约不匹配")
            prices = _ohlc(
                get("openprice"),
                get("highestprice"),
                get("lowestprice"),
                get("closeprice"),
                name="price",
            )
            contracts[code] = {
                "date": day,
                "contract": code,
                "provider": "中金所",
                **prices,
                "volume": _lots(get("volume")),
                "oi": _lots(get("openinterest")),
            }
            # Only an explicit same-session expiry can explain an OI reset.
            if get("expiredate") == stamp:
                contracts[code]["expiry"] = day
        if not contracts:
            raise ValueError("无股指期货日统计")
        return contracts
    except (ParseError, DefusedXmlException, TypeError, OverflowError) as exc:
        raise ValueError("中金所日统计文件无效") from exc


def official(day):
    # The exchange publishes this report over HTTP. Never accept it without a
    # separately fetched HTTPS source confirming the same instrument and price.
    try:
        r = httpx.get(
            url(day),
            headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": "http://www.cffex.com.cn/rtj/",
            },
            timeout=httpx.Timeout(4, connect=2),
        )
        r.raise_for_status()
        return parse(r.content, day)
    except httpx.HTTPError as exc:
        raise ValueError("中金所日统计不可用") from exc


def sina_daily(symbol, dates):
    if not re.fullmatch(r"I[FHCM]0", symbol) and not MONTH.fullmatch(symbol):
        raise ValueError("合约无效")
    try:
        rows = _get(f"{DAILY}?symbol={symbol}").json()
        result = {}
        for r in rows:
            day = r["d"]
            if day not in dates:
                continue
            if day in result:
                raise ValueError("重复交易日")
            result[day] = {
                "provider": "新浪",
                "date": day,
                "contract": symbol if len(symbol) == 6 else None,
                **_ohlc(r["o"], r["h"], r["l"], r["c"], name="price"),
                "volume": _lots(r["v"]),
                "oi": _lots(r["p"]),
            }
        return result
    except (TypeError, KeyError, OverflowError, ValueError) as exc:
        raise ValueError("新浪日线不可用") from exc


def identity(row):
    # Price is specifically excluded: it is the field under investigation.
    return tuple(row[field] for field in ("open", "high", "low", "volume", "oi"))


def match(symbol, records, day, daily, quote, external):
    """Resolve a continuous code independently for each day, including rollover."""

    def same_market(row):
        return (
            row
            and row.get("time", "").startswith(day + " ")
            and row["time"][11:] >= "15:00:00"
        )

    candidates = [
        r
        for code, r in records.items()
        if code.startswith(symbol[:2]) and r["date"] == day
    ]
    if len(symbol) == 6:
        candidates = [r for r in candidates if r["contract"] == symbol]
    else:
        hint = daily or (quote if same_market(quote) else None)
        if hint:
            if hint.get("date", day) != day:
                return None
            candidates = [
                r
                for r in candidates
                if identity(r) == identity(hint)
                and hint.get("contract") in (None, r["contract"])
            ]
        elif same_market(external):
            candidates = [
                r
                for r in candidates
                if r["contract"] == external.get("contract")
                and identity(r) == identity(external)
            ]
        else:
            return None
    return candidates[0] if len(candidates) == 1 else None
