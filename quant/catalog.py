"""A small starter watchlist, plus code-based lookup via the providers."""

import re


def asset(symbol, name, market, kind="stock"):
    return {"symbol": symbol, "name": name, "market": market, "kind": kind}


INDICES = [
    asset("000001.SS", "上证指数", "CN", "index"),
    asset("399001.SZ", "深证成指", "CN", "index"),
    asset("^GSPC", "标普 500", "US", "index"),
    asset("^IXIC", "纳斯达克", "US", "index"),
]
STARTERS = [
    asset("NVDA", "英伟达", "US"),
    asset("AAPL", "苹果", "US"),
    asset("600519.SS", "贵州茅台", "CN"),
    asset("300750.SZ", "宁德时代", "CN"),
    asset("510300.SS", "沪深300 ETF", "CN", "etf"),
    asset("QQQ", "纳指100 ETF", "US", "etf"),
    asset("110022", "易方达消费行业", "CN", "fund"),
    asset("IF0", "沪深300 主连", "CFFEX", "future"),
    asset("IC0", "中证500 主连", "CFFEX", "future"),
]
CATALOG = STARTERS + [
    asset("MSFT", "微软", "US"),
    asset("TSLA", "特斯拉", "US"),
    asset("AMZN", "亚马逊", "US"),
    asset("META", "Meta", "US"),
    asset("GOOGL", "谷歌", "US"),
    asset("AMD", "超威半导体", "US"),
    asset("TSM", "台积电", "US"),
    asset("BABA", "阿里巴巴", "US"),
    asset("SPY", "标普500 ETF", "US", "etf"),
    asset("GLD", "黄金 ETF", "US", "etf"),
    asset("601318.SS", "中国平安", "CN"),
    asset("600036.SS", "招商银行", "CN"),
    asset("002594.SZ", "比亚迪", "CN"),
    asset("000001.SZ", "平安银行", "CN"),
    asset("000858.SZ", "五粮液", "CN"),
    asset("688981.SS", "中芯国际", "CN"),
    asset("159915.SZ", "创业板 ETF", "CN", "etf"),
    asset("518880.SS", "黄金 ETF", "CN", "etf"),
    asset("161725", "招商中证白酒", "CN", "fund"),
    asset("IH0", "上证50 主连", "CFFEX", "future"),
    asset("IM0", "中证1000 主连", "CFFEX", "future"),
]
MARKETS = ("CN", "US", "CFFEX")


def resolve(symbol, kind):
    symbol = symbol.strip().upper().replace(".SH", ".SS")
    if kind == "fund":
        valid = re.fullmatch(r"\d{6}", symbol)
        market = "CN"
    elif kind == "future":
        valid = symbol in {"IF0", "IH0", "IC0", "IM0"}
        market = "CFFEX"
    elif kind in ("stock", "etf"):
        if re.fullmatch(r"\d{6}", symbol):
            symbol += ".SS" if symbol[0] in "569" else ".SZ"
        market = "CN" if symbol.endswith((".SS", ".SZ")) else "US"
        valid = re.fullmatch(
            r"\d{6}\.(?:SS|SZ)" if market == "CN" else r"[A-Z]{1,6}(-[A-Z])?", symbol
        )
    else:
        valid = False
    if not valid or symbol in {x["symbol"] for x in INDICES}:
        raise ValueError("请检查代码及资产类型。期货目前支持 IF0、IH0、IC0 和 IM0。")
    return next(
        (a for a in CATALOG if a["symbol"] == symbol),
        asset(symbol, symbol.split(".")[0], market, kind),
    )
