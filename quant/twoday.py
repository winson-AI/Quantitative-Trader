"""Two-session checks using the same exchange calendars and daily strategies.

Dates are exchange-local ISO labels. Pass the last completed date from the
market clock as `through`. No implicit wall clock, data fetching or persistence.
"""

from datetime import date, timedelta

from .sessions import _CHINA, _NYSE, _session_on_or_beyond
from .strategies import WARMUP, analyze

_DAY = timedelta(days=1)


def _calendar(market: str) -> dict[int, set[str]]:
    if market in ("CN", "CFFEX"):
        return _CHINA
    if market == "US":
        return _NYSE
    raise ValueError("未知市场")


def _date(value: str) -> date:
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("交易日期须为有效的 YYYY-MM-DD") from exc
    if day.isoformat() != value:
        raise ValueError("交易日期须使用 YYYY-MM-DD 格式")
    return day


def sessions(market: str, through: str, count: int = 2) -> list[str]:
    """Latest complete sequence through the inclusive cutoff, oldest first."""
    calendar = _calendar(market)
    if type(count) is not int or count < 0:
        raise ValueError("交易日数量须为非负整数")
    if not through:
        return []
    cursor = _date(through)
    result = []
    for _ in range(count):
        day = _session_on_or_beyond(cursor, -_DAY, calendar)
        if day is None:
            return []
        result.append(day.isoformat())
        cursor = day - _DAY
    return result[::-1]


def due(market: str, since: str, through: str) -> bool:
    """Two distinct market closes must lie strictly after the previous check."""
    if since:
        _date(since)
    days = sessions(market, through)
    return bool(days) and (not since or days[0] > since)


def next_date(market: str, since: str) -> str:
    """Second session strictly after since, or empty when coverage runs out."""
    calendar = _calendar(market)
    if not since:
        return ""
    cursor = _date(since)
    if cursor.year not in calendar:
        return ""
    for _ in range(2):
        cursor = _session_on_or_beyond(cursor + _DAY, _DAY, calendar)
        if cursor is None:
            return ""
    return cursor.isoformat()


def _measure(bars: list[dict], strategy: str, fee: float, params: dict) -> dict:
    # Running only days=2 would reset capital and re-buy an existing position,
    # losing its overnight return. Instead use the uninterrupted equity curve.
    full = analyze(bars, strategy, fee, params=params)["backtest"]
    baseline, first, last = [row["value"] for row in full["equity"][-3:]]
    # The existing engine counts fills cumulatively, including either side.
    # With exactly WARMUP bars prior to this window there were no fills yet.
    prior = 0
    if len(bars) > WARMUP + 2:
        prior = analyze(bars[:-2], strategy, fee, params=params)["backtest"]["trades"]
    drawdown = min(0.0, first / baseline - 1, last / max(baseline, first) - 1)
    return {
        "return_pct": round((last / baseline - 1) * 100, 6),
        "drawdown_pct": round(drawdown * 100, 6),
        "trades": full["trades"] - prior,
        "per_day": [
            round((first / baseline - 1) * 100, 6),
            round((last / first - 1) * 100, 6),
        ],
    }


def daily(
    bars: list[dict],
    strategy: str,
    fee: float,
    original: dict,
    candidate: dict,
    market: str,
    through: str,
) -> dict:
    """Two close-to-close net returns with carried positions and one fee model.

    The first close is the baseline. The final two dates are the observations.
    A missing baseline would silently turn day one's return into a longer span.
    """
    expected = sessions(market, through, count=3)
    if not expected:
        raise ValueError("交易日历不足，无法核验最近两个交易日")
    if type(fee) not in (int, float) or not 0 <= fee < 10_000:
        raise ValueError("单边费率须为有效基点数")
    history = []
    previous = date.min
    for bar in bars:
        try:
            day = _date(bar["date"])
        except (TypeError, KeyError) as exc:
            raise ValueError("日线记录缺少交易日期") from exc
        if day <= previous:
            raise ValueError("日线日期须严格递增")
        previous = day
        if bar["date"] <= expected[-1]:
            history.append(bar)
    if [b["date"] for b in history[-3:]] != expected:
        raise ValueError("缺少最近两个交易日或前一交易日的基准收盘数据")
    if len(history) < WARMUP + 2:
        raise ValueError(f"至少需要 {WARMUP} 条预热日线和两个完整交易日")
    before = _measure(history, strategy, fee, original)
    after = _measure(history, strategy, fee, candidate)
    return {
        "dates": expected[1:],
        "before": before,
        "after": after,
        "delta_pct": round(after["return_pct"] - before["return_pct"], 6),
    }
