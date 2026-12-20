"""Paper-only swing observation with month pinning and trading-time timeouts."""

from datetime import datetime, timedelta

from . import ih_night, risk, sessions, store, swing, swing_cost
from . import regime_service as svc


def trading_seconds(start, end):
    """Exclude exchange breaks, weekends and holidays, but no missed sessions."""
    if end < start:
        return float("inf")
    day = start.date()
    total = 0.0
    while day <= end.date():
        if day.year not in sessions._CHINA:
            return float("inf")
        if sessions._is_session(day, sessions._CHINA):
            for h, m in ((9, 30), (13, 0)):
                opened = datetime(day.year, day.month, day.day, h, m, tzinfo=svc.ZONE)
                total += max(
                    0,
                    (
                        min(end, opened + timedelta(hours=2)) - max(start, opened)
                    ).total_seconds(),
                )
        day += timedelta(days=1)
    return total


def _finish(state, item, side, p, now, fill=None, engine=swing):
    row = {
        k: p[k]
        for k in (
            "time",
            "side",
            "contract",
            "tracking",
            "trial",
            "issued",
            "promoted",
            "pricing",
        )
    }
    row["missed"] = not fill
    if fill:
        unit = swing.settle(p, *fill, p["pricing"])
        row.update(swing.scale(unit, p["size"]))
        if engine is ih_night:
            swing.mark(row["stressMarks"], row["stress"])
        account = item[svc._prefix(engine) + "_books"][side]
        cash = account["equity"]
        peak = account["peak"]
        account["halted"] |= (
            cash + row["worst"] <= peak * (1 - swing.LIMIT)
            or row["retrace"] >= (cash + row["retracePeak"]) * swing.LIMIT
        )
        account["peak"] = max(peak, cash + row["best"])
        account["equity"] = cash + row["net"]
        account["streak"] = account["streak"] + 1 if row["net"] < 0 else 0
        if account["streak"] >= 3:
            try:
                until = swing.next_day(row["exitTime"][:10])
            except ValueError:
                until = "9999-12-31"
            account.update(streak=0, blockedUntil=until)
        row.update(
            equity=account["equity"],
            halted=account["halted"],
            blockedUntil=account["blockedUntil"],
        )
    else:
        row.update(
            exitTime=now.strftime("%Y-%m-%d %H:%M:%S"),
            exitReason="原合约报价中断，漏评",
        )
    state.setdefault("_journal", []).append(
        (svc._journal(item["symbol"], side, engine), p["time"], row)
    )
    del item[svc._prefix(engine) + "_pending"][side]


def _track(state, item, side, p, now, valid, engine=swing):
    prev = svc._parse(p["lastQuote"])
    due = svc._parse(p["due"])
    if (
        not state.get("enabled", True)
        or trading_seconds(prev, now) > 35
        or now > due + timedelta(seconds=30)
    ):
        _finish(state, item, side, p, now, engine=engine)
        return
    main = item.get("quote") or {}
    using_main = valid and main.get("contract") == p["contract"]
    q = main if using_main else item.get("_dated", {}).get(p["contract"])
    if not q or q.get("contract") != p["contract"] or q["time"] <= p["lastQuote"]:
        return
    stamp = svc._parse(q["time"])
    if not timedelta(0) <= now - stamp <= timedelta(seconds=25):
        return
    price = q["price"]
    p["lastQuote"] = q["time"]
    sign = p["sign"]
    if sign * (price - p["stop"]) <= 0:
        reason = "跟踪止盈" if sign * (price - p["entry"]) > 0 else "止损"
        _finish(state, item, side, p, now, (price, q["time"], reason), engine)
    elif sign * (price - p["target"]) >= 0:
        _finish(state, item, side, p, now, (p["target"], q["time"], "目标止盈"), engine)
    elif stamp >= due:
        _finish(state, item, side, p, now, (price, q["time"], "到期平仓"), engine)
    else:
        # Never ratchet using the new main month's bars on a roll.
        if using_main:
            for bar in item["bars"][-3:]:
                if p["updated"] < bar["time"] <= q["time"] and svc._parse(
                    bar["time"]
                ) - timedelta(minutes=1) >= svc._parse(p["issued"]):
                    swing.ratchet(p, bar["close"])
                    p["updated"] = bar["time"]
        elif stamp.second == 0:
            swing.ratchet(p, price)
        pnl = swing_cost.fill(
            side,
            p["entry"],
            price,
            q["time"][:10] != p["time"][:10],
            p["pricing"],
            p["multiplier"],
        )
        net = pnl["net"]
        if engine is ih_night:
            swing.mark(p["stressMarks"], pnl["stress"] * p["size"])
        swing.mark(p, net)
        book = item[svc._prefix(engine) + "_books"][side]
        book["halted"] |= book["equity"] + net * p["size"] <= max(
            book["peak"], book["equity"] + p["best"] * p["size"]
        ) * (1 - swing.LIMIT)


def _previous(item, clock):
    day = clock["last_close_date"]
    for row in item.get("audit", {}).get("days", []):
        if row["day"] == day:
            return row["contract"]
    saved = store.get("swing_month", item["symbol"], {})
    if saved.get("day") == day and not saved.get("error"):
        return saved.get("contract")


def evaluate(state, item, now, clock, mode, valid, engine=swing):
    if item["symbol"] not in risk.MULTIPLIERS:
        return
    if engine is ih_night and item["symbol"] != "IH0":
        return
    positions = item.setdefault(svc._prefix(engine) + "_pending", {})
    for side, p in list(positions.items()):
        _track(state, item, side, p, now, valid, engine)
    if not valid or mode != "live" or not item["bars"]:
        return
    bars = item["bars"][-60:]
    stamp = bars[-1]["time"]
    times = ih_night.ENTRY_TIMES if engine is ih_night else ("10:30:00", "14:30:00")
    if (
        stamp[11:] not in times
        or len(bars) != 60
        or not timedelta(0) <= now - svc._parse(stamp) <= timedelta(seconds=25)
        or item.get(svc._prefix(engine) + "_last", {}).get("time", "") >= stamp
    ):
        return
    if len(risk.intraday._segments(bars)) != 1:
        return
    ctx = svc._context(item, clock, state.get("_journal", []), engine)
    if not ctx["current"]:
        return
    trial = ctx["latest"]
    q = item["quote"]
    code = _previous(item, clock)
    if engine is ih_night and not stamp < q["time"] <= now.strftime(
        "%Y-%m-%d %H:%M:%S"
    ):
        return
    if not code or code != q.get("contract"):
        return
    f = ih_night.features(bars) if engine is ih_night else risk.features(bars)
    last = {
        "time": stamp,
        "trial": trial["id"],
        "side": "flat",
        "reason": "未触发波段入场",
        "promoted": False,
    }
    item[svc._prefix(engine) + "_last"] = last
    signals = []
    for side in swing.SIDES:
        policy = trial[side]
        key = policy["rule"]
        if side in positions or not engine.decision(f, side, key):
            continue
        book = item.setdefault(svc._prefix(engine) + "_books", {}).setdefault(
            side, risk.book()
        )
        if risk.blocked(book, stamp[:10]):
            last["reason"] = "连亏或回撤限制，暂停入场"
            continue
        try:
            p = engine.position(
                f,
                side,
                key,
                q["price"],
                code,
                trial["fees"],
                trial["multiplier"],
                **(
                    {"gap95": ctx.get("gap95", trial["gap95"])}
                    if engine is ih_night
                    else {}
                ),
            )
        except ValueError:
            last["reason"] = "持有期或合约校验未通过"
            continue
        size = p["dynamicLots"] if policy["sizing"] == "dynamic" else 1
        capacity = min(
            book["equity"] * risk.RISK, book["equity"] - book["peak"] * (1 - risk.LIMIT)
        )
        eligible = bool(
            not p["overBudget"]
            and p["riskPerLot"] * size <= capacity
            and size
            * (q["price"] + trial["fees"]["tick"] * (trial["fees"]["slip"] + 1))
            * trial["multiplier"]
            <= min(book["equity"], risk.CAPITAL)
        )
        can_issue = eligible and ctx["forward"][side]["active"]
        if engine is ih_night:
            p["overBudget"] = not eligible
            p["stressMarks"] = {
                "best": 0.0,
                "worst": 0.0,
                "retrace": 0.0,
                "retracePeak": 0.0,
            }
        p.update(
            issued=q["time"],
            updated=stamp,
            lastQuote=q["time"],
            size=size,
            pricing=trial["fees"],
            tracking=policy["tracking"],
            trial=trial["id"],
            promoted=False,
        )
        positions[side] = p
        last["reason"] = "仅记录波段模拟，未获方向提醒资格"
        if can_issue:
            signals.append(side)
    if len(signals) == 1 and not any(p["promoted"] for p in positions.values()):
        side = signals[0]
        p = positions[side]
        reason = f"{code} {'偏多' if side == 'long' else '偏空'} · 模拟 {p['size']} 手 · 止损 {p['stop']:.1f} · 目标 {p['target']:.1f} · 最晚 {p['due'][:16]}"
        p["promoted"] = True
        last.update(side=side, promoted=True, reason=reason)
        return side, reason
    if len(signals) > 1:
        last["reason"] = "多空信号冲突，暂停方向提醒"


def summary(item, clock, mode, engine=swing):
    if item["symbol"] not in risk.MULTIPLIERS:
        return None
    ctx = svc._context(item, clock, engine=engine)
    ctx["positions"] = [
        dict(
            side=side,
            lots=p["size"],
            **{k: p[k] for k in ("entry", "contract", "due", "stop", "target")},
        )
        for side, p in item.get(svc._prefix(engine) + "_pending", {}).items()
    ]
    last = item.get(svc._prefix(engine) + "_last")
    if not ctx["current"]:
        ctx["reason"] = ctx["error"] or (
            "等待五年隔夜验证" if engine is ih_night else "等待三年波段验证"
        )
    elif mode != "live":
        ctx["reason"] = "非有效入场时段"
    elif not _previous(item, clock) or _previous(item, clock) != (
        item.get("quote") or {}
    ).get("contract"):
        ctx["reason"] = "昨日主力月份与当前报价未匹配，暂停新提醒"
    elif (
        last
        and last["trial"] == ctx["latest"]["id"]
        and item["bars"]
        and last["time"] == item["bars"][-1]["time"]
    ):
        side = last["side"]
        ctx["reason"] = last["reason"]
        if last["promoted"]:
            if (
                side in item.get(svc._prefix(engine) + "_pending", {})
                and ctx["forward"][side]["active"]
            ):
                ctx["signal"] = side
            else:
                ctx["reason"] = "模拟已经结束或暂停"
    else:
        ctx["reason"] = "等待下一次波段判断"
    return ctx
