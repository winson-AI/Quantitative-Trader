"""Local, one-instrument tick calibration. No network, storage or logging.

Each date is an equal-weight observation. Excursions run from the first
observed trade of the session, never across an overnight gap. Thresholds
are candidates for a subsequent close-based test, not simulated tick fills.
"""

import csv
import re
from datetime import datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from io import StringIO
from itertools import groupby
from statistics import median
from zoneinfo import ZoneInfo

from .sessions import market_clock

MAX_BYTES = 5 * 1024 * 1024
MAX_RECORDS = 100_000
_COLUMNS = {
    "timestamp": "timestamp datetime time tradetime 时间戳 时间 日期时间 交易时间 成交时间 行情时间",
    "price": "price last lastprice tradeprice 价格 现价 最新价 成交价 成交价格",
    "volume": "volume vol qty size quantity 成交量 成交数量 成交股数 数量 成交量(股) 成交量(手)",
    "symbol": "symbol ticker code tscode stockcode instrumentid 代码 股票代码 证券代码 标的代码 合约 合约代码",
}
_ALIASES = {name: key for key, names in _COLUMNS.items() for name in names.split()}
_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}"
    r"(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|[+-][0-9]{2}:?[0-5][0-9])?"
)
_NUMBER = re.compile(r"\+?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,2})?")


def _symbols(asset: dict) -> set[str]:
    symbol = asset["symbol"].strip().upper()
    if asset["market"] == "CN":
        code, _, suffix = symbol.partition(".")
        exchanges = ("SH", "SS", "XSHG") if suffix in {"SH", "SS"} else ("SZ", "XSHE")
        aliases = {code}
        for x in exchanges:
            aliases.update((f"{code}.{x}", f"{x}{code}", f"{x}.{code}"))
        return aliases
    if asset["market"] == "US":
        return {symbol, symbol.replace("-", "."), f"{symbol}.US", f"US.{symbol}"}
    return {symbol, f"{symbol}.CFFEX", f"CFFEX.{symbol}"}


def _csv(text: str):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("请提供含时间和价格列的 Tick 数据")
    try:
        if len(text) > MAX_BYTES or len(text.encode("utf-8")) > MAX_BYTES:
            raise ValueError("Tick 数据不能超过 5 MiB")
    except UnicodeEncodeError:
        raise ValueError("请使用 UTF-8 编码") from None
    stream = StringIO(text.lstrip("\ufeff \r\n"), newline="")
    header = stream.readline()
    stream.seek(0)
    separator = "\t" if "\t" in header else ","
    reader = csv.reader(stream, delimiter=separator, strict=True, skipinitialspace=True)
    fields = next(reader, [])
    columns = {}
    for idx, name in enumerate(fields):
        key = _ALIASES.get(re.sub(r"[\s_-]", "", name.lower()))
        if key:
            if key in columns:
                raise ValueError("Tick 表头含重复列，同一字段只能出现一次")
            columns[key] = idx
    if not {"timestamp", "price"} <= columns.keys():
        raise ValueError("表头必须包含 timestamp 和 price，可选 volume 和 symbol")
    return reader, len(fields), columns


def _timestamp(value: str, zone: ZoneInfo, line: int) -> datetime:
    value = value.strip().upper()
    if value.endswith(" UTC"):
        value = value[:-4] + "Z"
    if "/" in value[:10]:
        value = value[:10].replace("/", "-") + value[10:]
    if _TIMESTAMP.fullmatch(value):
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is None:
                return parsed.replace(tzinfo=zone)
            return parsed.astimezone(zone)
        except (ValueError, OverflowError):
            pass
    raise ValueError(f"第 {line} 行日期或时间无效，请使用 ISO 日期和时间")


def _number(value: str, line: int, *, volume=False) -> Decimal:
    value = value.strip()
    if len(value) <= 40 and _NUMBER.fullmatch(value):
        number = Decimal(value)
        if number > 0 or volume:
            return number
    label = "成交量须为非负数" if volume else "价格须为正数"
    raise ValueError(f"第 {line} 行{label}")


def _ticks(reader, width, columns, asset, now):
    zone = ZoneInfo(market_clock(asset["market"], now)["timezone"])
    symbols = _symbols(asset)
    previous = None
    count = 0
    for row in reader:
        if not row or (len(row) == 1 and not row[0].strip()):
            continue
        count += 1
        if count > MAX_RECORDS:
            raise ValueError("单次最多导入 100000 条 Tick")
        line = reader.line_num
        if len(row) != width:
            raise ValueError(f"第 {line} 行列数与表头不符")
        if (
            "symbol" in columns
            and row[columns["symbol"]].strip().upper() not in symbols
        ):
            raise ValueError(f"第 {line} 行代码与所选标的不符")
        if "volume" in columns:
            _number(row[columns["volume"]], line, volume=True)
        stamp = _timestamp(row[columns["timestamp"]], zone, line)
        if stamp > now:
            raise ValueError(f"第 {line} 行含未来时间")
        if previous and stamp < previous:
            raise ValueError(f"第 {line} 行时间倒序，请按成交先后排列")
        previous = stamp
        yield stamp, _number(row[columns["price"]], line), line


def _excursion(market: str, ticks):
    first, base, first_line = next(ticks)
    opening = first.replace(hour=9, minute=30, second=0, microsecond=0)
    if market_clock(market, opening)["state"] != "open":
        raise ValueError(f"第 {first_line} 行不在已知交易日内")
    # Reuse the application calendar for NYSE half days. Include auction
    # timestamps at the exact close and the final print before the CN break.
    closing = opening.replace(hour=15, minute=0)
    if market == "US":
        early = market_clock(market, closing)["state"] == "closed"
        closing = closing.replace(hour=13 if early else 16)
    low = high = base
    last = first
    count = 1

    def check_session(stamp, line):
        lunch = market != "US" and time(11, 30) < stamp.time() < time(13)
        if lunch or not opening <= stamp <= closing:
            raise ValueError(f"第 {line} 行不在常规交易时段内")

    check_session(first, first_line)
    for last, price, line in ticks:
        check_session(last, line)
        count += 1
        low, high = min(low, price), max(high, price)
    if first == last:
        raise ValueError("每个交易日至少需要 2 个不同时间的 Tick")
    sparse = count < 30 or max(first - opening, closing - last) > timedelta(minutes=5)
    return (
        first,
        last,
        count,
        (base - low) * 100 / base,
        (high - base) * 100 / base,
        sparse,
    )


def _candidate(value: Decimal) -> float:
    bounded = min(Decimal(50), max(Decimal("0.1"), value))
    return float(bounded.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def summarize_ticks(text: str, asset: dict, now: datetime) -> dict:
    """Return aggregate statistics and percentage points, with no submitted rows."""
    if asset["kind"] == "fund":
        raise ValueError("场外基金按净值计价，不支持 Tick 校准")
    if now.utcoffset() is None:
        raise ValueError("当前时间须包含时区")
    down, up = [], []
    start = None
    count = 0
    sparse = False
    try:
        reader, width, columns = _csv(text)
        records = _ticks(reader, width, columns, asset, now)
        for _, group in groupby(records, key=lambda record: record[0].date()):
            first, end, n, decline, rise, partial = _excursion(asset["market"], group)
            start = start or first
            count += n
            down.append(decline)
            up.append(rise)
            sparse |= partial
    except csv.Error:
        raise ValueError("CSV 格式有误，请检查引号、分隔符及字段长度") from None

    if not count:
        raise ValueError("请至少提供 2 条 Tick")
    moves = [max(a, b) for a, b in zip(down, up, strict=True) if a or b]
    if not moves:
        raise ValueError("样本没有日内价格变化，无法校准")
    adverse, favorable = median(down), median(up)
    notes = [
        "以每日首笔为基准，取各日最大跌幅、涨幅的中位数作为收盘止损、止盈候选，四舍五入到 0.1%。"
    ]
    if not adverse or not favorable:
        notes.append("中位数为零的方向，改用有波动日期中单日最大绝对涨跌幅的中位数。")
    stop, target = adverse or median(moves), favorable or median(moves)
    if any(not Decimal("0.1") <= x <= 50 for x in (stop, target)):
        notes.append("候选阈值已限制在 0.1% 至 50% 之间。")
    if len(down) < 5 or sparse:
        notes.append("样本不足 5 日或日内覆盖有限，测得的波动可能偏低。")
    if "symbol" not in columns:
        notes.append("数据未含代码列，请确认属于当前标的。")
    return {
        "count": count,
        "days": len(down),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "last_date": end.date().isoformat(),
        "adverse_pct": round(float(adverse), 6),
        "favorable_pct": round(float(favorable), 6),
        "stop_loss": _candidate(stop),
        "take_profit": _candidate(target),
        "notes": notes,
    }
