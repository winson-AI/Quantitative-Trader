"""Live failover with one binding per trading date and contract."""

from datetime import datetime, timedelta

from . import alternate_futures, eastmoney_futures, vendor_futures
from .reconcile import safe


def query_symbols(items, now):
    """Ask for actual months in the same batch, including the expiry rollover."""
    contracts = list(items)
    for symbol in items:
        if len(symbol) != 3:
            continue
        for offset in range(10):
            year, m = divmod(now.month - 1 + offset, 12)
            if offset < 3 or (m + 1) % 3 == 0:
                contracts.append(
                    f"{symbol[:2]}{(now.year + year) % 100:02d}{m + 1:02d}"
                )
    return list(dict.fromkeys(contracts))


def _fresh(q, now):
    if not q:
        return False
    stamp = datetime.fromisoformat(q["time"]).replace(tzinfo=now.tzinfo)
    return timedelta(0) <= now - stamp <= timedelta(seconds=25)


def _different(a, b):
    # Adjacent trades in one second are not necessarily the same observation.
    return (
        a["time"] == b["time"]
        and a["volume"] == b["volume"]
        and a["price"] != b["price"]
    )


def _confirmed(a, b):
    return (
        a.get("quantity_time", a["time"])
        == a["time"]
        == b["time"]
        == b.get("quantity_time", b["time"])
        and a["volume"] == b["volume"]
        and a["price"] == b["price"]
    )


def _current(s, item, p, universe, now, same_batch):
    day = now.date().isoformat()
    if len(s) == 6:
        return s
    old = item.get("binding", {})
    pinned = old.get("contract") if old.get("date") == day else None
    if p and p["time"][:10] == day:
        match = eastmoney_futures.matching_contract(
            s, p, same_batch
        ) or eastmoney_futures.matching_contract(s, p, universe)
        if match:
            if pinned and match != pinned:
                item.pop("binding", None)
                item["route_issue"] = "盘中月份合约发生变化，暂停本次扫描"
                item["anchor"] = None
                return None
            item["binding"] = {"date": day, "contract": match}
            return match
    return pinned


def route(items, primary, now, fetch_minutes):
    """Batch the whole exchange; query extra providers only on degraded paths."""
    universe = safe(eastmoney_futures.fetch_universe)
    for item in items.values():
        item.update(route_issue="", live_sources=[])
    same_batch = {k: v for k, v in primary.items() if len(k) == 6}
    codes = {
        s: _current(s, item, primary.get(s), universe, now, same_batch)
        for s, item in items.items()
    }
    # If a continuous series is unmapped, never silently switch to another
    # vendor's idea of the main month.
    need = set()
    for s, item in items.items():
        p = primary.get(s)
        alt = universe.get(codes[s])
        if codes[s] and (
            (not _fresh(p, now) and not _fresh(alt, now))
            or (_fresh(p, now) and _fresh(alt, now) and _different(p, alt))
        ):
            need.add(codes[s])
    third = safe(alternate_futures.fetch_quotes, sorted(need)) if need else {}
    last = [s for s in need if not _fresh(third.get(s), now)]
    fourth = safe(vendor_futures.fetch_quotes, last) if last else {}
    result = {}
    rescue = {}
    for s, item in items.items():
        code = codes[s]
        if item["route_issue"]:
            continue
        p = primary.get(s)
        opts = [
            (name, b)
            for name, b in [
                ("新浪", p),
                ("东方财富", universe.get(code)),
                ("天勤", third.get(code)),
                ("唯爱期货", fourth.get(code)),
            ]
            if _fresh(b, now)
            and (not item["quote"] or b["time"] >= item["quote"]["time"])
        ]
        if code and not _fresh(p, now) and len(s) == 3:
            # A fallback may never cross the daily rollover silently.
            opts = [
                (k, v)
                for k, v in opts
                if not p or p["time"][:10] != v["time"][:10] or p["open"] == v["open"]
            ]
        if len(opts) >= 2 and _different(opts[0][1], opts[1][1]):
            opts = [
                (k, v)
                for k, v in opts
                if any(_confirmed(v, b) for j, b in opts if j != k)
            ]
            if not opts:
                item["route_issue"] = "同刻快照冲突，等待第二个独立来源确认"
                continue
        if not opts:
            if p:
                result[s] = p
            continue
        name, q = opts[0]
        result[s] = {**q, "symbol": s, "provider": name, "contract": code}
        item["live_sources"] = [n for n, _ in opts]
        if s not in fetch_minutes or not code:
            continue
        bars = fetch_minutes[s]
        latest = bars[-1] if bars else None
        morning = now.hour < 12
        start = now.replace(
            hour=9 if morning else 13,
            minute=30 if morning else 0,
            second=0,
            microsecond=0,
        )
        if (
            not latest
            or (
                now - start >= timedelta(seconds=90)
                and latest["time"]
                < (now - timedelta(seconds=90)).strftime("%Y-%m-%d %H:%M:%S")
            )
            or (latest["time"] == q["time"] and latest["close"] != q["price"])
        ):
            rescue[s] = code
    if rescue:
        backup = safe(
            alternate_futures.fetch_bundle, sorted(set(rescue.values())), now, count=240
        )
        for s, code in rescue.items():
            data = [
                b
                for b in backup.get(code, [])
                if b["time"][:10] == now.date().isoformat()
            ]
            if not data or data[-1]["time"] > result[s]["time"]:
                continue
            last_bar = data[-1]
            current = fetch_minutes[s]
            if current and last_bar["time"] < current[-1]["time"]:
                continue
            if last_bar["time"] < (now - timedelta(seconds=90)).strftime(
                "%Y-%m-%d %H:%M:%S"
            ):
                continue
            if (
                last_bar["time"] == result[s]["time"]
                and last_bar["close"] != result[s]["price"]
            ):
                continue
            fetch_minutes[s] = [
                b for b in fetch_minutes[s] if b["time"][:10] < now.date().isoformat()
            ] + data
            items[s]["minute_source"] = "天勤"
    return result
