"""Complete, unadjusted CFFEX month contracts for one-night simulations.

At entry only yesterday's main month is known. At exit the same position
may require the month observed two sessions ago. Never fill either leg with
the new main month merely because today's closing report selected it.
"""

from datetime import date, datetime, timedelta

from . import alternate_futures, cffex, learning_data, sentinel_review, store, twoday
from .sentinel_learning import _digest
from .sessions import _CHINA, _session_on_or_beyond, market_clock


def expiry(contract: str) -> str:
    """Third Friday, rolled to the next CFFEX trading day on a holiday.

    Contract tables (IF, IH, IC, IM):
    http://www.cffex.com.cn/cn/hs300.html
    http://www.cffex.com.cn/cn/sz50gzqh.html
    http://www.cffex.com.cn/cn/zz500.html
    http://www.cffex.com.cn/cn/zz1000.html
    """
    if not isinstance(contract, str) or not cffex.MONTH.fullmatch(contract):
        raise ValueError("需要股指期货月份合约")
    middle = date(2000 + int(contract[2:4]), int(contract[4:]), 15)
    friday = middle + timedelta(days=(4 - middle.weekday()) % 7)
    delivery = _session_on_or_beyond(friday, timedelta(days=1), _CHINA)
    if not delivery:
        raise ValueError(f"{contract} 到期日超出交易日历")
    return delivery.isoformat()


def _pair(symbol, days, pair, now):
    """Open only the exact holdout reviewed and saved by the sentinel."""
    state = sentinel_review._current(symbol)
    report = state.get("latest") or {}
    saved = store.get("learning_input", symbol) or {}
    if (
        len(days) != 2
        or state.get("error")
        or report.get("symbol") != symbol
        or report.get("dates") != days
        or not report.get("id")
        or saved.get("id") != report["id"]
        or saved.get("bars") != pair
        or saved.get("digest") != _digest(saved["bars"])
    ):
        raise ValueError("留出数据与双日核验报告不符")
    learning_data.verify_pair(report, pair, now)
    return [
        {
            "day": v["day"],
            "contract": v["contract"],
            "bars": pair[i * 240 : (i + 1) * 240],
        }
        for i, v in enumerate(report["validation"])
    ]


def _previous(code, day, now):
    """Cache only after checking all 240 actual minutes against the same month."""
    ref = learning_data._exchange(day).get(code)
    if (
        not ref
        or ref.get("date") != day
        or ref.get("contract") != code
        or ref.get("provider") != "中金所"
        or ("expiry" in ref and ref["expiry"] != expiry(code))
    ):
        raise ValueError(f"{day} {code} 缺少匹配的中金所日报")
    area = "swing_minutes/" + code
    cached = store.get(area, day)
    if (
        isinstance(cached, dict)
        and cached.get("daily") == ref
        and cached.get("minuteSource") == "天勤"
        and isinstance(cached.get("bars"), list)
        and len(cached["bars"]) == 240
    ):
        try:
            return learning_data._verify(cached["bars"], day, now, ref)
        except (KeyError, TypeError, ValueError):
            pass
    raw = alternate_futures.fetch_history(code, now, 240, through=day)
    if len(raw) != 240:
        raise ValueError(f"{day} {code} 原合约分钟数异常")
    bars = learning_data._verify(raw, day, now, ref)
    store.write(area, day, {"daily": ref, "minuteSource": "天勤", "bars": bars})
    return bars


def load(
    symbol: str,
    days: list[str],
    now: datetime,
    *,
    pair: list[dict] | None = None,
    previous_days: list[dict] | None = None,
) -> list[dict]:
    """Return requested dates only. previous_days supplies frozen roll context.

    Delivery day can still be used for an exit. A caller planning overnight
    entry must compare its intended exit date with the prior month's expiry.
    Development reads no sentinel report or held-out snapshot.
    """
    prior = previous_days or []
    if (
        symbol not in learning_data.SYMBOLS
        or not days
        or len(prior) > 2
        or days[-1] > market_clock("CFFEX", now)["last_close_date"]
        or [p["day"] for p in prior] + days
        != twoday.sessions("CFFEX", days[-1], len(prior) + len(days))
    ):
        raise ValueError("跨日样本需要连续已收盘交易日")
    records = (
        learning_data.history(symbol, days, now)
        if pair is None
        else _pair(symbol, days, pair, now)
    )
    if [r["day"] for r in records] != days:
        raise ValueError("主连日期与请求区间不符")
    recent, result = [], []
    for row in [*prior, *records]:
        day, code = row["day"], row["contract"]
        last = expiry(code)
        if code[:2] != symbol[:2] or last < day or row.get("expiry", last) != last:
            raise ValueError(f"{day} 主连月份或到期日无效")
        if day >= days[0]:
            previous = {
                old: _previous(old, day, now)
                for old in dict.fromkeys(recent)
                if old != code and day <= expiry(old)
            }
            result.append(
                {
                    "day": day,
                    "contract": code,
                    "bars": row["bars"],
                    "expiry": last,
                    "previous": previous,
                }
            )
        recent = [*recent[-1:], code]
    return result
