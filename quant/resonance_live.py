"""Paper monitoring for independently selected multi-horizon long/short rules."""

from datetime import timedelta

from . import intraday, risk
from . import regime_service as svc
from . import resonance as model
from .learning_data import SYMBOLS


def _features(item, engine=model):
    bars = item["bars"]
    if len(bars) < 60:
        return None
    return engine.features(intraday._segments(bars[-60:])[-1])


def _close(state, item, side, p, now, engine, fill=None):
    row = {
        "tracking": p["tracking"],
        "trial": p["trial"],
        "time": p["time"],
        "side": side,
        "pricing": p["pricing"],
        "issued": p["issued"],
        "missed": not fill,
        "promoted": p["promoted"],
    }
    if fill:
        price, reason = fill
        settle = risk.unit_trade if engine is risk else model.settle
        trade = settle(p, price, item["quote"]["time"], reason, p["pricing"])
        if engine is risk:
            trade = risk.post(item["risk_books"][side], trade, p["lots"])
        row.update(trade)
    else:
        row.update(
            exitTime=now.strftime("%Y-%m-%d %H:%M:%S"), exitReason="行情中断，漏评"
        )
    area = svc._journal(item["symbol"], side, engine)
    state.setdefault("_journal", []).append((area, p["time"], row))
    del item[svc._prefix(engine) + "_pending"][side]


def _track(state, item, side, p, now, valid, engine):
    """Exit on fresh observations. Do not reconstruct ticks during an outage."""
    previous = svc._parse(p["lastQuote"])
    due = svc._parse(p["due"])
    if now - previous > timedelta(seconds=35) or now > due + timedelta(seconds=30):
        _close(state, item, side, p, now, engine)
        return
    q = item["quote"]
    if not valid or not q or q["time"] <= p["lastQuote"]:
        return
    if p.get("contract") and q.get("contract") and p["contract"] != q["contract"]:
        _close(state, item, side, p, now, engine)
        return
    p["lastQuote"] = q["time"]
    price = q["price"]
    if engine is risk:
        risk.observe(p, price)
    if (price - p["stop"]) * p["sign"] <= 0:
        reason = "跟踪止盈" if (price - p["entry"]) * p["sign"] > 0 else "止损"
        _close(state, item, side, p, now, engine, (price, reason))
    elif (price - p["target"]) * p["sign"] >= 0:
        _close(state, item, side, p, now, engine, (p["target"], "目标止盈"))
    elif q["time"] >= p["due"]:
        _close(state, item, side, p, now, engine, (price, "到期平仓"))
    else:
        # Only completed minutes entirely after the paper entry can ratchet
        # the next quote's risk levels. Never use the pre-entry high or low.
        for bar in item["bars"][-3:]:
            if not p["updated"] < bar["time"] <= q["time"]:
                continue
            if svc._parse(bar["time"]) - svc._parse(p["updated"]) != timedelta(
                minutes=1
            ):
                _close(state, item, side, p, now, engine)
                return
            if svc._parse(bar["time"]) - timedelta(minutes=1) >= svc._parse(
                p["issued"]
            ):
                model.ratchet(p, bar, p["previousClose"])
            p.update(previousClose=bar["close"], updated=bar["time"])


def evaluate(state, item, now, clock, mode, valid, engine=model):
    if item["symbol"] not in SYMBOLS:
        return None
    prefix = svc._prefix(engine)
    positions = item.setdefault(prefix + "_pending", {})
    for side, p in list(positions.items()):
        _track(state, item, side, p, now, valid, engine)
    if mode != "live" or not valid or not item["bars"]:
        return None
    stamp = item["bars"][-1]["time"]
    t = svc._parse(stamp)
    start = t.replace(
        hour=9 if t.hour < 12 else 13, minute=30 if t.hour < 12 else 0, second=0
    )
    if (
        t.minute % 5
        or not timedelta(minutes=60) <= t - start <= timedelta(minutes=105)
        or not timedelta(0) <= now - t <= timedelta(seconds=25)
        or item.get(prefix + "_last", {}).get("time", "") >= stamp
    ):
        return None
    f = _features(item, engine)
    if not f:
        return None
    context = svc._context(item, clock, state.get("_journal", []), engine)
    if not context["current"]:
        return None
    trial = context["latest"]
    last = {
        "trial": trial["id"],
        "time": stamp,
        "side": "flat",
        "promoted": False,
        "reason": "当前没有新的共振入场信号",
    }
    item[prefix + "_last"] = last
    for side in model.SIDES:
        if side in positions:
            continue
        policy = trial[side]
        kind = engine.decision(f, side, policy["rule"])
        if not kind:
            continue
        promoted = False  # Both retired horizon engines are observation-only.
        q = item["quote"]
        key = policy["rule"]
        base = risk.RULES[key][0] if engine is risk else key
        p = model.position(f, side, base, q["price"], kind)
        if engine is risk:
            account = item.setdefault("risk_books", {}).setdefault(side, risk.book())
            risk.prepare(p, key, f, trial["fees"], risk.MULTIPLIERS[item["symbol"]])
            p["lots"] = risk.size(account, p)
            if not p["lots"]:
                last["reason"] = "回撤或连亏限制，或风险预算不足一手"
                continue
        p.update(
            issued=q["time"],
            lastQuote=q["time"],
            updated=stamp,
            previousClose=item["bars"][-1]["close"],
            tracking=policy["tracking"],
            trial=trial["id"],
            promoted=promoted,
            pricing=trial["fees"],
            contract=q.get("contract"),
        )
        positions[side] = p
        reason = (
            kind
            + (" · 偏多" if side == "long" else " · 偏空")
            + (" · 通过验证" if promoted else " · 仅模拟观察")
        )
        if engine is risk:
            reason += f" · 模拟 {p['lots']} 手 · 止损 {p['stop']:.1f} · 目标 {p['target']:.1f}"
        last.update(side=side, reason=reason, promoted=promoted)
        if promoted:
            return side, reason
        break
    return None


def summary(item, clock, mode, engine=model):
    prefix = svc._prefix(engine)
    if item["symbol"] not in SYMBOLS:
        return None
    ctx = svc._context(item, clock, engine=engine)
    ctx.update(
        frames=[],
        positions=[
            {
                k: p[k]
                for k in ("side", "entry", "stop", "target", "due", "promoted", "lots")
                if k in p
            }
            for p in item.get(prefix + "_pending", {}).values()
        ],
    )
    f = _features(item, engine)
    if f:
        ctx["frames"] = [
            {"minutes": n, "points": p}
            for n, p in zip(model.WINDOWS, f["points"], strict=True)
        ]
        up = sum(x > 0 for x in f["points"])
        down = sum(x < 0 for x in f["points"])
        ctx["market"] = (
            "三周期同涨" if up == 3 else "三周期同跌" if down == 3 else "周期分化"
        )
    if not ctx["current"]:
        ctx["reason"] = ctx["error"] or "等待有效滚动验证，暂停方向提醒"
    elif mode != "live":
        ctx["reason"] = "非有效预测时段，仅展示已收盘分钟线"
    elif not f:
        ctx["reason"] = "等待本时段满 60 根连续分钟线"
    else:
        last = item.get(prefix + "_last")
        if (
            not last
            or last["trial"] != ctx["latest"]["id"]
            or last["time"] != f["time"]
        ):
            ctx["reason"] = "等待下一次多周期判断"
        else:
            ctx["reason"] = last["reason"]
            side = last["side"]
            if (
                last["promoted"]
                and side in item.get(prefix + "_pending", {})
                and ctx["forward"][side]["active"]
            ):
                ctx["signal"] = side
            elif last["promoted"]:
                ctx["reason"] = "信号已结束或暂停"
    return ctx
