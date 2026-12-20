"""Regular sessions only. All dates and wall times are exchange-local.

Annual data, reviewed 2026-12-19. Update the weekday closure sets and
early closes as notices are issued, including any emergency closures.

SSE / SZSE
https://www.sse.com.cn/disclosure/announcement/general/c/c_20201224_5286949.shtml
https://www.sse.com.cn/disclosure/announcement/general/c/c_20211220_5662606.shtml
https://www.sse.com.cn/disclosure/announcement/general/c/c_20221227_5714458.shtml
https://www.sse.com.cn/disclosure/announcement/general/c/c_20231226_5733939.shtml
https://www.sse.com.cn/lawandrules/sselawsrules2025/trade/universal/c/c_20260424_10816492.shtml
https://www.sse.com.cn/disclosure/announcement/general/c/c_20241223_10767108.shtml
https://www.sse.com.cn/disclosure/announcement/general/c/c_20251222_10802507.shtml
https://www.szse.cn/disclosure/notice/t20251222_618087.html
2027 A-share dates are provisional pending the exchange notices, based
on the State Council calendar and the CFFEX index futures notice.
https://www.forestry.gov.cn/lyj/1/szxx/20261105/695102.html

CFFEX index futures
https://www.hongtaqh.com/wsyyt/ywgg/202012/20201224_4167.html
https://www.nanhua.net/news/2021/12/d649f591-7768-4b32-ba3a-de312ccff135.html
https://www.hongtaqh.com/wsyyt/ywgg/202301/20230117_4748.html
https://m.hicend.com.cn/h5/CommonArticleDetail/10939
http://www.cffex.com.cn/hs300/
https://bocifco.com.cn/newsinfo.aspx?cid=3&id=50023
http://www.cffex.com.cn/cn/jystz/20261218/48964.html

NYSE
https://www.nyse.com/publicdocs/ICE_NYSE_2025_Yearly_Trading_Calendar.pdf
https://www.nyse.com/trade/hours-calendars
"""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

_TIMEZONES = {"CN": "Asia/Shanghai", "CFFEX": "Asia/Shanghai", "US": "America/New_York"}
_OPEN = time(9, 30)
_LEAD = timedelta(minutes=5)
_DAY = timedelta(days=1)


def _dates(mmdd: str) -> set[str]:
    return set(mmdd.split())


# MMDD. Weekends remain closed even on Chinese make-up workdays.
_CHINA = {
    2021: _dates(
        "0101 0211 0212 0215 0216 0217 0405 0503 0504 0505 0614 0920 0921 1001 1004 1005 1006 1007"
    ),
    2022: _dates(
        "0103 0131 0201 0202 0203 0204 0404 0405 0502 0503 0504 0603 0912 1003 1004 1005 1006 1007"
    ),
    2023: _dates(
        "0102 0123 0124 0125 0126 0127 0405 0501 0502 0503 0622 0623 0929 1002 1003 1004 1005 1006"
    ),
    2024: _dates(
        "0101 0209 0212 0213 0214 0215 0216 0404 0405 0501 0502 0503 0610 0916 0917 1001 1002 1003 1004 1007"
    ),
    2025: _dates(
        "0101 0128 0129 0130 0131 0203 0204 0404 0501 0502 0505 0602 1001 1002 1003 1006 1007 1008"
    ),
    2026: _dates(
        "0101 0102 0216 0217 0218 0219 0220 0223 0406 0501 0504 0505 0619 0925 1001 1002 1005 1006 1007"
    ),
    2027: _dates(
        "0101 0205 0208 0209 0210 0211 0212 0405 0503 0504 0505 0609 0915 1001 1004 1005 1006 1007"
    ),
}
_NYSE = {
    2025: _dates("0101 0109 0120 0217 0418 0526 0619 0704 0901 1127 1225"),
    2026: _dates("0101 0119 0216 0403 0525 0619 0703 0907 1126 1225"),
    2027: _dates("0101 0118 0215 0326 0531 0618 0705 0906 1125 1224"),
    2028: _dates("0117 0221 0414 0529 0619 0704 0904 1123 1225"),
}
_NYSE_HALF_DAYS = {
    "2025-07-03",
    "2025-11-28",
    "2025-12-24",
    "2026-11-27",
    "2026-12-24",
    "2027-11-26",
    "2028-07-03",
    "2028-11-24",
}


def _is_session(day: date, closures: dict[int, set[str]]) -> bool:
    return day.weekday() < 5 and day.strftime("%m%d") not in closures[day.year]


def _session_on_or_beyond(
    day: date, step: timedelta, closures: dict[int, set[str]]
) -> date | None:
    while day.year in closures:
        if _is_session(day, closures):
            return day
        day += step
    return None


def market_clock(market: str, now: datetime) -> dict[str, str]:
    """Return the next morning open, T−5 and the latest completed daily bar date.

    The next open stays on today during preparation. Lunch never starts a
    second preparation window. Unknown dates are empty strings so stale data
    cannot be mistaken for a recent close after the calendar expires.
    """
    if market not in _TIMEZONES:
        raise ValueError(f"未知市场 {market}")
    if now.utcoffset() is None:
        raise ValueError("now 必须包含时区")
    zone = ZoneInfo(_TIMEZONES[market])
    local = now.astimezone(zone)
    today = local.date()
    us = market == "US"
    closures = _NYSE if us else _CHINA

    state, last_close, next_open, next_prepare, note = "closed", "", "", "", ""
    if today.year not in closures:
        note = f"{today.year} 年交易日历待更新，自动准备已暂停"
    else:
        opening = datetime.combine(today, _OPEN, zone)
        close_hour = 16 if us else 15
        if us and today.isoformat() in _NYSE_HALF_DAYS:
            close_hour = 13
        closing = opening.replace(hour=close_hour, minute=0)
        if _is_session(today, closures):
            if opening - _LEAD <= local < opening:
                state = "preopen"
            elif opening <= local < closing:
                lunch = not us and time(11, 30) <= local.time() < time(13)
                state = "break" if lunch else "open"

        prior = _session_on_or_beyond(
            today if local >= closing else today - _DAY, -_DAY, closures
        )
        # Last regular session before each calendar's first supported year.
        last_close = (
            prior.isoformat() if prior else ("2024-12-31" if us else "2020-12-31")
        )
        upcoming = _session_on_or_beyond(
            today if local < opening else today + _DAY, _DAY, closures
        )
        if upcoming:
            start = datetime.combine(upcoming, _OPEN, zone)
            next_open = start.isoformat()
            next_prepare = (start - _LEAD).isoformat()
            if market == "CN" and upcoming.year == 2027:
                note = "2027 年 A 股暂按国务院及中金所日历安排，以沪深交易所公告为准"
        else:
            note = f"{today.year + 1} 年交易日历待更新"
    return {
        "market": market,
        "timezone": zone.key,
        "local_date": today.isoformat(),
        "state": state,
        "open_time": _OPEN.strftime("%H:%M"),
        "next_open": next_open,
        "next_prepare": next_prepare,
        "last_close_date": last_close,
        "calendar_note": note,
    }


def prepare_for(market: str, now: datetime) -> str | None:
    """Session key to run once per market, allowing catch-up until the close."""
    clock = market_clock(market, now)
    return clock["local_date"] if clock["state"] != "closed" else None
