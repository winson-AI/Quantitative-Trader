"""Public daily history for research. No API credentials or trading access.

`verified` means the downloaded series passed structural and price checks,
and any matching secondary quote agreed. The verification text explicitly
distinguishes single-source checks from cross-provider checks. The caller
decides freshness relative to the last completed exchange session.
"""

import json
import math
import re
from datetime import date, datetime
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

import httpx

_SH = ZoneInfo("Asia/Shanghai")
_NY = ZoneInfo("America/New_York")
_US_INDEX = {"^GSPC": ".INX", "^IXIC": ".IXIC", "^DJI": ".DJI"}
_PRICES = ("open", "high", "low", "close")
_PARSE_ERRORS = (
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
    ArithmeticError,
    OSError,
)
_HISTORY = 680


def _bar(day, opening, high, low, close, volume):
    return {
        "date": day,
        "open": float(opening),
        "high": float(high),
        "low": float(low),
        "close": float(close),
        "volume": float(volume),
    }


def _check(bars, zone):
    if len(bars) < 2:
        raise ValueError("可用日线不足两条")
    previous = ""
    today = datetime.now(zone).date()
    for bar in bars:
        day = date.fromisoformat(bar["date"])
        if bar["date"] != day.isoformat() or day > today or previous >= bar["date"]:
            raise ValueError("日期越界、重复或乱序")
        previous = bar["date"]
        if not all(math.isfinite(bar[k]) and bar[k] > 0 for k in _PRICES):
            raise ValueError("无效价格")
        if not all(bar["low"] <= bar[k] <= bar["high"] for k in ("open", "close")):
            raise ValueError("价格超出日内区间")
        if not math.isfinite(bar["volume"]) or bar["volume"] < 0:
            raise ValueError("无效成交量")


def _get(client, url):
    headers = {}
    if urlsplit(url).netloc.endswith((".sina.com.cn", ".sinajs.cn")):
        headers["Referer"] = "https://finance.sina.com.cn/"
    return client.get(url, headers=headers).raise_for_status()


def _tencent_bar(row, code):
    volume = float(row[5]) * (1 if code.startswith("us") else 100)
    return _bar(row[0], row[1], row[3], row[4], row[2], volume)


def _tencent_raw(client, code, day, count=10):
    # The US endpoint requires an adjustment argument but has no hfqday.
    # Only use the explicitly unadjusted "day" series from the response.
    action, mode = ("usfqkline", "hfq") if code.startswith("us") else ("fqkline", "")
    url = f"https://web.ifzq.gtimg.cn/appstock/app/{action}/get?param={code},day,,,{count},{mode}"
    rows = _get(client, url).json()["data"][code]["day"]
    return _tencent_bar({r[0]: r for r in rows}[day], code)


def _tencent(client, code, through):
    us = code.startswith("us")
    action = "usfqkline" if us else "fqkline"
    url = f"https://web.ifzq.gtimg.cn/appstock/app/{action}/get?param={code},day,,,"
    payload = _get(client, url + f"{_HISTORY},qfq").json()["data"][code]
    rows = payload.get("qfqday") or payload["day"]
    bars = [_tencent_bar(r, code) for r in rows if r[0] <= through]
    # On an ex-date the provider has already adjusted yesterday's close.
    # Anchor the series to the retained session's actual traded price.
    if bars and rows[-1][0] > through and "qfqday" in payload:
        last = _tencent_raw(client, code, bars[-1]["date"], _HISTORY)
        if last["close"] != bars[-1]["close"]:
            ratio = last["close"] / bars[-1]["close"]
            for bar in bars[:-1]:
                for key in _PRICES:
                    bar[key] = round(bar[key] * ratio, 8)
        bars[-1] = last
    return bars


def _yahoo(client, symbol, through):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(symbol)}?interval=1d&range=3y"
    stock = _get(client, url).json()["chart"]["result"][0]
    meta = stock["meta"]
    if meta["symbol"] != symbol or meta["currency"] != "USD":
        raise ValueError("美股代码或币种不匹配")
    values = stock["indicators"]["quote"][0]
    adjusted = stock["indicators"]["adjclose"][0]["adjclose"]
    rows = []
    for i, ts in enumerate(stock["timestamp"]):
        day = datetime.fromtimestamp(ts, _NY).date().isoformat()
        if day <= through and values["close"][i] is not None:
            rows.append((i, day))
    if not rows:
        return []
    # Preserve adjusted returns, normalized to the last included raw close.
    last = rows[-1][0]
    anchor = values["close"][last] / adjusted[last]
    bars = []
    for i, day in rows[-_HISTORY:]:
        factor = adjusted[i] * anchor / values["close"][i]
        digits = meta.get("priceHint", 2) if i == last else 8
        prices = [round(values[k][i] * factor, digits) for k in _PRICES]
        bars.append(_bar(day, *prices, values["volume"][i]))
    return bars


def _fund(client, symbol, through):
    # Parse JSON literals only. Never execute remote JavaScript.
    text = _get(client, f"https://fund.eastmoney.com/pingzhongdata/{symbol}.js").text
    if not re.search(rf'var fS_code\s*=\s*"{symbol}"', text) or re.search(
        r"ishb\s*=\s*true", text
    ):
        raise ValueError("代码不符或不支持货币基金")
    match = re.search(r"var Data_netWorthTrend\s*=\s*(\[.*?\])\s*;", text, re.DOTALL)
    if not match:
        raise ValueError("缺少基金单位净值")
    bars = []
    factor = 1.0
    rows = json.loads(match[1])
    for i in reversed(range(len(rows))):
        row = rows[i]
        day = datetime.fromtimestamp(row["x"] / 1000, _SH).date().isoformat()
        if day > through:
            continue
        nav = float(row["y"]) * factor
        # No intraday prices or traded volume exist for OTC daily NAVs.
        bars.append(_bar(day, nav, nav, nav, nav, 0))
        if len(bars) == _HISTORY:
            break
        if row.get("unitMoney") and i:
            # Distributions and splits are included in the published daily return.
            factor = (
                nav / (1 + float(row["equityReturn"]) / 100) / float(rows[i - 1]["y"])
            )
    return bars[::-1]


def _futures(client, symbol, through):
    url = "https://stock2.finance.sina.com.cn/futures/api/json.php/InnerFuturesNewService.getDailyKLine"
    rows = _get(client, f"{url}?symbol={symbol}").json()
    return [
        _bar(r["d"], r["o"], r["h"], r["l"], r["c"], r["v"])
        for r in rows
        if r["d"] <= through
    ][-_HISTORY:]


def _us_quote(client, symbol):
    code = "us" + _US_INDEX.get(symbol, symbol.replace("-", "."))
    body = _get(client, f"https://qt.gtimg.cn/q={code}").text
    if not body.startswith(f'v_{code}="'):
        raise ValueError("缺少美股报价")
    fields = body.split('"')[1].split("~")
    if not re.fullmatch(re.escape(code[2:]) + r"(?:\.[A-Z]+)?", fields[2]):
        raise ValueError("报价代码不匹配")
    return "us" + fields[2], fields[30][:10], float(fields[3])


def _sina_rows(client, code, count):
    url = "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData"
    return _get(client, f"{url}?symbol={code}&scale=240&ma=no&datalen={count}").json()


def _sina_history(client, code, through, index):
    """Network fallback. Rescale only with factors relative to the retained close."""
    rows = [r for r in _sina_rows(client, code, _HISTORY) if r["day"] <= through]
    factors = []
    if not index:
        url = f"https://finance.sina.com.cn/realstock/company/{code}/qfq.js"
        text = _get(client, url).text
        match = re.match(rf"\s*var\s+{code}qfq\s*=\s*", text)
        if not match:
            raise ValueError("复权信息无效")
        payload, _ = json.JSONDecoder().raw_decode(text, match.end())
        factors = sorted(payload["data"], key=lambda x: x["d"], reverse=True)
        if int(payload["total"]) != len(factors):
            raise ValueError("复权信息不完整")

    def adjustment(day):
        if not factors:
            return 1.0, 0.0
        f = next((item for item in factors if item["d"] <= day), None)
        if f is None or float(f.get("s", 1)) != 1:
            raise ValueError("缺少有效复权信息或存在暂不支持的基金折算")
        scale = float(f["f"])
        if not math.isfinite(scale) or scale <= 0:
            raise ValueError("复权系数无效")
        return scale, float(f.get("u", 0))

    anchor, offset = adjustment(rows[-1]["day"])
    bars = []
    for row in rows:
        scale, cash = adjustment(row["day"])
        values = [
            round((float(row[k]) / scale - cash + offset) * anchor, 8) for k in _PRICES
        ]
        bars.append(_bar(row["day"], *values, row["volume"]))
    return bars


def _cn_quote(client, code, day):
    body = _get(client, f"https://qt.gtimg.cn/q={code}").text
    if not body.startswith(f'v_{code}="'):
        return None
    fields = body.split('"')[1].split("~")
    if fields[2] == code[2:] and fields[30][:8] == day.replace("-", ""):
        return float(fields[3])
    return None


def _sina_check(client, code, day):
    if code.startswith(("sh", "sz")):
        rows = _sina_rows(client, code, 10)
        return {r["day"]: float(r["close"]) for r in rows}.get(day)
    body = _get(client, f"https://hq.sinajs.cn/list={code}").text
    if not body.startswith(f'var hq_str_{code}="'):
        return None
    fields = body.split('"')[1].split(",")
    date_col, price_col = (36, 3) if code.startswith("nf_") else (4, 1)
    return float(fields[price_col]) if fields[date_col] == day else None


def _download(client, asset, through):
    market, kind, symbol = asset["market"], asset["kind"], asset["symbol"]
    check_label = "新浪财经"
    us_quote = None
    if market == "US" and (
        symbol in _US_INDEX or re.fullmatch(r"[A-Z]{1,6}(?:-[A-Z])?", symbol)
    ):
        try:
            us_quote = _us_quote(client, symbol)
        except (httpx.HTTPError, *_PARSE_ERRORS):
            pass
        try:
            bars = _yahoo(client, symbol, through)
            source = "Yahoo Finance"
            url = f"https://finance.yahoo.com/quote/{quote(symbol)}/history/"
            check_label = "腾讯财经"
        except httpx.HTTPError:
            if not us_quote:
                raise
            code = us_quote[0]
            bars = _tencent(client, code, through)
            source, url = "腾讯财经", f"https://gu.qq.com/{code}"
            check_label = "腾讯同源报价"
    elif market == "CN" and kind == "fund" and re.fullmatch(r"[0-9]{6}", symbol):
        code = f"f_{symbol}"
        bars = _fund(client, symbol, through)
        source, url = "天天基金", f"https://fund.eastmoney.com/{symbol}.html"
    elif market == "CN" and re.fullmatch(r"[0-9]{6}\.(SS|SZ)", symbol):
        code = ("sh" if symbol.endswith(".SS") else "sz") + symbol[:6]
        try:
            bars = _tencent(client, code, through)
            source, url = "腾讯财经", f"https://gu.qq.com/{code}"
        except httpx.HTTPError:
            bars = _sina_history(client, code, through, kind == "index")
            source, url = (
                "新浪财经",
                f"https://finance.sina.com.cn/realstock/company/{code}/nc.shtml",
            )
            check_label = "腾讯财经"
    elif market == "CFFEX" and re.fullmatch(r"I[FHCM]0", symbol):
        code = f"nf_{symbol}"
        bars = _futures(client, symbol, through)
        source, url = (
            "新浪财经",
            f"https://finance.sina.com.cn/futures/quotes/{symbol}.shtml",
        )
        check_label = "新浪同源报价"
    else:
        raise ValueError("不支持的市场或代码")

    _check(bars, _NY if market == "US" else _SH)
    day, price = bars[-1]["date"], bars[-1]["close"]
    try:
        if market == "US":
            other = None
            if us_quote and us_quote[1] == day:
                other = us_quote[2]
            elif us_quote and us_quote[1] > day:
                other = _tencent_raw(client, us_quote[0], day)["close"]
        elif market == "CN" and source == "新浪财经":
            other = _cn_quote(client, code, day)
        else:
            other = _sina_check(client, code, day)
    except (httpx.HTTPError, *_PARSE_ERRORS):
        other = None

    verified = True
    if kind in {"stock", "etf", "future"} and not bars[-1]["volume"]:
        verified = False
        verification = "最近一日成交量为零，请检查停牌或数据延迟"
    elif other is None or not math.isfinite(other) or other <= 0:
        verification = "单源校验通过，暂无同日报价复核"
    elif math.isclose(price, other, rel_tol=0.0001, abs_tol=0.00005):
        verification = f"已与{check_label}核对同日价格"
    else:
        verified = False
        verification = f"同日价格不符，{source} {price:g}，{check_label} {other:g}"
    return {
        "bars": bars,
        "source": source,
        "url": url,
        "verified": verified,
        "verification": verification,
    }


def fetch_bars(asset: dict, *, through: str | None = None) -> dict:
    """Fetch daily bars up to an inclusive local ISO date. Supply the completed session."""
    if through is None:
        through = (
            datetime.now(_NY if asset["market"] == "US" else _SH).date().isoformat()
        )
    elif not through or date.fromisoformat(through).isoformat() != through:
        raise ValueError("缺少有效收盘日期")
    headers = {"User-Agent": "Mozilla/5.0"}
    try:
        with httpx.Client(
            timeout=httpx.Timeout(5, connect=3), headers=headers
        ) as client:
            return _download(client, asset, through)
    except httpx.HTTPError as exc:
        raise ValueError("行情服务连接失败，请稍后重试") from exc
    except _PARSE_ERRORS as exc:
        raise ValueError("无法读取有效历史数据，请检查代码或数据源") from exc
