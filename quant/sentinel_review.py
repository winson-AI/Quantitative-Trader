"""Persistent CFFEX reviews, separate from the live signal and alert path.

Replay uses the current hypothetical round-trip cost. Journal totals are
observations made by the monitor, including observation-only calls, using
each call's original cost. Missing observations are never backfilled.
"""

import json
import threading
from datetime import datetime
from hashlib import sha256
from math import isfinite
from zoneinfo import ZoneInfo

from . import intraday, store
from .sessions import market_clock
from .twoday import due, next_date, sessions

_ZONE = ZoneInfo("Asia/Shanghai")
_CURRENT = "sentinel_review"
_LOCK = threading.RLock()
_FIELDS = ("open", "high", "low", "close", "volume", "oi")
_TIMES = tuple(
    f"{minute // 60:02d}:{minute % 60:02d}:00"
    for opening in (9 * 60 + 30, 13 * 60)
    for minute in range(opening + 1, opening + 121)
)


def _archive(symbol):
    return f"sentinel_reviews/{symbol}"


def _current(symbol):
    return store.get(_CURRENT, symbol, {"latest": None, "error": ""})


def summary(symbol: str) -> dict:
    """Current report and up to ten other distinct versions, newest first."""
    with _LOCK:
        state = _current(symbol)
        latest = state["latest"]
        history = store.recent(_archive(symbol), 11) if latest else []
        return {
            **state,
            "history": [r for r in history if r["id"] != latest["id"]][:10],
            "next_date": next_date("CFFEX", latest["through"]) if latest else "",
        }


def _needed(state, cost, through):
    latest = state["latest"]
    return bool(
        not latest
        or state["error"]
        or latest["cost"] != cost
        or latest["journal"]["pending"]
        or due("CFFEX", latest["through"], through)
    )


def needs_update(symbol: str, cost: float, now: datetime) -> bool:
    """Whether a fresh download is needed. The caller controls retry backoff."""
    through = market_clock("CFFEX", now)["last_close_date"]
    return _needed(_current(symbol), cost, through)


def _window(bars, dates, cutoff):
    # A live response can contain older minutes and part of today's session.
    # Only a complete pair ending at the required close qualifies.
    selected = []
    for bar in bars:
        stamp = bar["time"]
        if stamp > cutoff:
            raise ValueError("分钟行情包含未来时间")
        if stamp[:10] not in dates:
            continue
        values = {key: bar[key] for key in _FIELDS}
        if not all(type(v) in (float, int) and isfinite(v) for v in values.values()):
            raise ValueError("分钟行情含无效数值")
        # Normalize equivalent numeric representations for the audit fingerprint.
        selected.append({"time": stamp, **{k: float(v) for k, v in values.items()}})
    expected = [f"{day} {t}" for day in dates for t in _TIMES]
    if [b["time"] for b in selected] != expected:
        raise ValueError(f"{'、'.join(dates)} 均需完整且有序的 240 根分钟线")
    return selected


def _counters():
    return {
        "samples": 0,
        "wins": 0,
        "net": 0.0,
        "missed": 0,
        "pending": 0,
        "observed": 0,
    }


def _journal(symbol, dates, cutoff):
    stats = {**_counters(), "long": _counters(), "short": _counters()}
    audit = []
    for key, row in sorted(store.items("sentinel_calls/" + symbol).items()):
        if not isinstance(row, dict):
            raise TypeError("预测台账记录无效")
        stamp = row.get("time", key)
        if stamp[:10] not in dates or max(stamp, row.get("issued", "")) > cutoff:
            continue
        side, status = row["side"], row["status"]
        # At a historical cutoff, a later adjudication was still pending.
        if max(row.get("checked", ""), row.get("end", "")) > cutoff:
            status = "待复核"
        if side not in ("long", "short") or status not in ("待复核", "漏评", "已复核"):
            raise ValueError("预测台账方向或复核状态无效")
        observed = bool(row.get("observation"))
        net = row["net"] if status == "已复核" else None
        if status == "已复核" and (type(net) not in (float, int) or not isfinite(net)):
            raise ValueError("预测台账净点数无效")
        # A correction to the original call or settlement is auditable even
        # when its aggregate net does not change. Never include future outcomes.
        visible = dict(row, status=status)
        if status == "待复核":
            for field in ("checked", "end", "exit", "net"):
                visible.pop(field, None)
        audit.append((key, visible))
        for group in (stats, stats[side]):
            group["observed"] += int(observed)
            if status == "已复核":
                group["samples"] += 1
                group["wins"] += int(net > 0)
                group["net"] = round(group["net"] + net, 8)
            elif status == "漏评":
                group["missed"] += 1
            else:
                group["pending"] += 1
    return stats, audit


def _report(symbol, dates, bars, cost, now, validation=None):
    cutoff = now.strftime("%Y-%m-%d %H:%M:%S")
    window = _window(bars, dates, cutoff)
    replay = intraday.replay(window, cost)
    journal, audit = _journal(symbol, dates, cutoff)
    # Include the full numeric input, so even a provider correction that leaves
    # replay totals unchanged produces a distinct, auditable revision.
    payload = json.dumps(
        [
            symbol,
            float(cost),
            window,
            replay,
            audit,
            [(v["contract"], v["selected"]) for v in validation or []],
        ],
        sort_keys=True,
        allow_nan=False,
        separators=(",", ":"),
    )
    fingerprint = sha256(payload.encode()).hexdigest()
    area = _archive(symbol)
    if prior := store.get(area, fingerprint):
        return prior, []
    recent = store.recent(area, 1)
    revision = (
        recent[0]["revision"] + 1 if recent and recent[0]["dates"] == dates else 1
    )
    report = {
        "id": fingerprint,
        "fingerprint": fingerprint,
        "revision": revision,
        "symbol": symbol,
        "created": now.isoformat(),
        "dates": dates,
        "start": dates[0],
        "through": dates[-1],
        "minutes": len(window),
        "cost": float(cost),
        "replay": replay,
        "journal": journal,
        "validation": validation or [],
    }
    return report, [(area, fingerprint, report)]


def refresh(
    symbol: str,
    bars: list[dict],
    cost: float,
    now: datetime,
    *,
    force: bool = False,
    problem: str = "",
    validation: list | None = None,
) -> dict:
    """Persist a new closed-session review or leave the last good report intact."""
    through = market_clock("CFFEX", now)["last_close_date"]
    with _LOCK:
        state = _current(symbol)
        latest = state["latest"]
        writes = []
        try:
            if problem:
                raise ValueError(problem)
            if not bars:
                raise ValueError("未取得最新分钟行情，等待重试")
            dates = sessions("CFFEX", through)
            if len(dates) != 2 or dates[-1] != through:
                raise ValueError("交易日历不足，无法复核最近两个交易日")
            if latest and through < latest["through"]:
                raise ValueError("复核日期早于已保存结果")
            # A same-pair call can carry a correction to bars or the journal.
            if (
                not force
                and not _needed(state, cost, through)
                and latest["through"] != through
            ):
                return summary(symbol)
            report, writes = _report(
                symbol, dates, bars, cost, now.astimezone(_ZONE), validation
            )
            if validation and len(symbol) == 3:
                # Publish a reproducible input alongside the verified report,
                # independent of the live chart's much shorter rolling window.
                window = _window(
                    bars, dates, now.astimezone(_ZONE).strftime("%Y-%m-%d %H:%M:%S")
                )
                payload = json.dumps(
                    window, sort_keys=True, separators=(",", ":"), allow_nan=False
                )
                writes.append(
                    (
                        "learning_input",
                        symbol,
                        {
                            "id": report["id"],
                            "bars": window,
                            "digest": sha256(payload.encode()).hexdigest(),
                        },
                    )
                )
            if not state["error"] and latest == report and not writes:
                return summary(symbol)
            state = {"latest": report, "error": ""}
        except ValueError as exc:
            state["error"] = str(exc)
        except (KeyError, TypeError, ArithmeticError):
            state["error"] = "分钟行情或预测台账字段无效"
        store.write_many([*writes, (_CURRENT, symbol, state)])
        return summary(symbol)
