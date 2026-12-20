"""Price alerts and forward scoring for one CFFEX symbol at a time.

The feed validates trading dates and freshness. Quote times are Beijing wall
times. Missing prices are never inferred from old quotes or historical bars.
"""

from copy import deepcopy
from datetime import datetime, time, timedelta
from decimal import Decimal
from math import isfinite
from zoneinfo import ZoneInfo

_BEIJING = ZoneInfo("Asia/Shanghai")
_HORIZON = timedelta(minutes=5)
_GRACE = timedelta(seconds=30)
_SESSIONS = ((time(9, 30), time(11, 30)), (time(13), time(15)))


def _number(value, *, allow_zero=False):
    if (
        type(value) not in (int, float)
        or not isfinite(value)
        or value < 0
        or (value == 0 and not allow_zero)
    ):
        raise ValueError("价格须为正数，往返成本须为非负数")
    return value


def crossings(previous: float, price: float, levels: list[dict]) -> list[dict]:
    """A move to or through a threshold fires once, in the configured order."""
    previous, price = _number(previous), _number(price)
    if previous == price:
        return []
    direction = "up" if price > previous else "down"
    hits = []
    for level in levels:
        threshold = _number(level["price"])
        if level["direction"] not in (direction, "both"):
            continue
        if previous < threshold <= price or previous > threshold >= price:
            hits.append({**level, "direction": direction})
    return hits


def _snapshot(book):
    totals = {"samples": 0, "wins": 0, "net": 0.0}
    return {
        **totals,
        "long": totals.copy(),
        "short": totals.copy(),
        "missed": 0,
        "pending": None,
        "recent": [],
        "last_time": "",
        **deepcopy(book),
    }


def _expire_pending(book, stamp):
    if book["pending"]:
        deadline = datetime.fromisoformat(book["pending"]["due"]) + _GRACE
        if stamp > deadline:
            book["missed"] += 1
            book["pending"] = None
            # A delayed packet cannot reopen an expired window.
            book["last_time"] = max(book["last_time"], deadline.isoformat(" "))


def expire(book: dict, now: datetime) -> dict:
    """Advance the timeout clock even during a feed outage."""
    if now.utcoffset() is None:
        raise ValueError("当前时间缺少时区")
    result = _snapshot(book)
    _expire_pending(result, now.astimezone(_BEIJING).replace(tzinfo=None))
    return result


def _settle(book, end, price):
    entry = book["pending"]
    # Use quoted decimal values so e.g. a 0.2 point gain with 0.2 cost is flat.
    change = Decimal(str(price)) - Decimal(str(entry["price"]))
    net = (change if entry["side"] == "long" else -change) - Decimal(str(entry["cost"]))
    outcome = {**entry, "end": end, "exit": price, "net": float(net)}
    for totals in (book, book[entry["side"]]):
        totals["samples"] += 1
        totals["wins"] += int(net > 0)
        totals["net"] = float(Decimal(str(totals["net"])) + net)
    book["recent"] = [outcome, *book["recent"][:29]]
    book["pending"] = None


def advance(book: dict, quote: dict, side: str, cost: float) -> dict:
    """Consume a fresh quote once. Settle before considering the next signal."""
    if side not in ("long", "short", "flat"):
        raise ValueError("方向须为 long、short 或 flat")
    price = _number(quote["price"])
    cost = _number(cost, allow_zero=True)
    text = quote["time"]
    stamp = datetime.fromisoformat(text)
    if stamp.tzinfo is not None or stamp.microsecond or stamp.isoformat(" ") != text:
        raise ValueError("报价时间须使用北京时间，精确至秒")

    result = _snapshot(book)
    if text <= result["last_time"]:
        return result
    _expire_pending(result, stamp)
    result["last_time"] = text
    closing = next(
        (end for start, end in _SESSIONS if start <= stamp.time() <= end), None
    )
    if closing is None or stamp.weekday() >= 5:
        return result

    if result["pending"]:
        if text < result["pending"]["due"]:
            return result
        _settle(result, text, price)

    due = stamp + _HORIZON
    if side != "flat" and due.time() <= closing:
        result["pending"] = {
            "time": text,
            "price": price,
            "due": due.isoformat(" "),
            "side": side,
            "cost": cost,
        }
    return result
