"""Independent, fail-closed research worker and five-minute paper journal."""

import json
import logging
from datetime import datetime, timedelta
from threading import Lock
from zoneinfo import ZoneInfo

from . import (
    horizon_audit,
    ih_night,
    ih_source,
    regime,
    resonance,
    risk,
    store,
    swing,
    swing_cost,
    swing_data,
    twoday,
)
from . import learning_data as data
from .sentinel_learning import _digest
from .sessions import market_clock

ZONE = ZoneInfo("Asia/Shanghai")
log = logging.getLogger(__name__)
busy = set()
lock = Lock()


def pricing():
    file = store.DB.parent / "regime-fees.json"
    if not file.exists():
        return regime.DEFAULT.copy()
    try:
        custom = json.loads(file.read_text(encoding="utf-8"))
        if not isinstance(custom, dict) or set(custom) != {"open", "close", "slip"}:
            raise ValueError
        return regime.validate_fees({**regime.DEFAULT, **custom})
    except (ValueError, TypeError, OSError, OverflowError) as e:
        raise ValueError("regime-fees.json 配置无效，暂停方向提醒") from e


def _fees(engine):
    base = pricing()
    if engine not in (swing, ih_night):
        return base
    file = store.DB.parent / "swing-fees.json"
    overnight = swing_cost.DEFAULT["overnight"]
    if file.exists():
        try:
            obj = json.loads(file.read_text(encoding="utf-8"))
            if not isinstance(obj, dict) or set(obj) != {"overnight"}:
                raise ValueError
            overnight = obj["overnight"]
        except (TypeError, ValueError, OSError) as exc:
            raise ValueError("swing-fees.json 平昨费率配置无效") from exc
    return swing_cost.validate_fees({**base, "overnight": overnight})


def _prefix(engine):
    if engine is ih_night:
        return "ih"
    if engine is swing:
        return "swing"
    if engine is risk:
        return "risk"
    return "multi" if engine is resonance else "regime"


def _area(symbol, engine=regime):
    return _prefix(engine) + "_trials/" + symbol


def _target(report, fees, engine=regime):
    if engine is ih_night:
        return _digest([engine.VERSION, ih_source.VERSION, report["id"], fees])
    return _digest([engine.VERSION, report["id"], fees])


def _build_ih(report, now, fees):
    """Freeze selection, then commit independent results before opening the pair."""
    symbol = report["symbol"]
    dates = ih_night.dates(report["through"])
    cut = -(ih_night.INDEPENDENT + 2)
    if symbol != "IH0" or dates[-2:] != report["dates"]:
        raise ValueError("IH0 五年区间与已核验报告不符")
    development = swing_data.load(symbol, dates[:cut], now)
    train_id = _digest([symbol, ih_night.VERSION, ih_source.VERSION, fees, development])
    frozen = store.get("ih_frozen", train_id)
    if not frozen:
        frozen = ih_night.walk(development, fees)
        frozen.update(trainId=train_id, locked=datetime.now(ZONE).isoformat())
        store.write("ih_frozen", train_id, frozen)

    sample = swing_data.load(symbol, dates[cut:-2], now, previous_days=development[-2:])
    independent_id = _digest([train_id, sample])
    checked = store.get("ih_independent", independent_id)
    if not checked:
        checked = ih_night.independent(frozen, development, sample)
        checked.update(
            independentId=independent_id, checked=datetime.now(ZONE).isoformat()
        )
        store.write("ih_independent", independent_id, checked)

    pair = store.get("learning_input", symbol, {})
    if pair.get("id") != report["id"] or pair.get("digest") != _digest(
        pair.get("bars", [])
    ):
        raise ValueError("IH0 双日留出数据与报告不一致")
    final = swing_data.load(
        symbol, dates[-2:], now, pair=pair["bars"], previous_days=sample[-2:]
    )
    result = ih_night.validate(checked, development + sample, final)
    history = development + sample + final
    result.update(
        id=_target(report, fees, ih_night),
        symbol=symbol,
        report_id=report["id"],
        pairHash=pair["digest"],
        holdoutHash=_digest(final),
        created=datetime.now(ZONE).isoformat(),
        contracts={d["day"]: d["contract"] for d in history},
        extraMonths=sum(len(d["previous"]) for d in history),
    )
    return result


def build(report, now, fees, engine=regime):
    if engine is ih_night:
        return _build_ih(report, now, fees)
    symbol = report["symbol"]
    dates = (
        risk.dates(report["through"])
        if engine in (risk, swing)
        else twoday.sessions("CFFEX", report["through"], engine.LENGTH)
    )
    if not dates or dates[-2:] != report["dates"]:
        raise ValueError("交易日历不足或与留出区间不符")
    history = (
        swing_data.load(symbol, dates[:-2], now)
        if engine is swing
        else data.history(symbol, dates[:-2], now)
    )
    train_id = _digest([symbol, engine.VERSION, fees, history])
    frozen = store.get(_prefix(engine) + "_frozen", train_id)
    if not frozen:
        frozen = (
            swing.walk(history, fees, symbol)
            if engine is swing
            else engine.walk(
                [b for day in history for b in day["bars"]],
                dates[:-2],
                fees,
                **({"symbol": symbol} if engine is risk else {}),
            )
        )
        if engine is resonance:
            prior = history[-regime.DEVELOP :]
            archive = store.get(
                "regime_frozen", _digest([symbol, regime.VERSION, fees, prior])
            )
            if not archive:
                archive = regime.walk(
                    [b for d in prior for b in d["bars"]],
                    [d["day"] for d in prior],
                    fees,
                )
            frozen["audit"] = horizon_audit.from_trial(symbol, prior, archive)
        frozen.update(trainId=train_id, locked=datetime.now(ZONE).isoformat())
        store.write(_prefix(engine) + "_frozen", train_id, frozen)
    # Load the two final sessions only after committing both direction choices.
    pair = store.get("learning_input", symbol, {})
    if pair.get("id") != report["id"] or pair.get("digest") != _digest(
        pair.get("bars", [])
    ):
        raise ValueError("两日留出数据与已核验报告不一致")
    data.verify_pair(report, pair["bars"], now)
    if engine is swing:
        holdout = swing_data.load(
            symbol, dates[-2:], now, pair=pair["bars"], previous_days=history[-2:]
        )
        result = swing.validate(frozen, holdout)
        result.update(
            holdoutHash=_digest(holdout),
            extraMonths=sum(len(d["previous"]) for d in history + holdout),
        )
        base_fees = {k: fees[k] for k in regime.DEFAULT}
        prior = store.get(_area(symbol, risk), _target(report, base_fees, risk))
        for side in swing.SIDES:
            result[side]["prior"] = (
                swing_cost.prior(
                    prior[side]["roll"], side, base_fees, result["multiplier"]
                )
                if prior
                else None
            )
    else:
        result = engine.validate(frozen, pair["bars"], dates[-2:])
    result.update(
        id=_target(report, fees, engine),
        symbol=symbol,
        report_id=report["id"],
        pairHash=pair["digest"],
        created=datetime.now(ZONE).isoformat(),
        contracts={d["day"]: d["contract"] for d in history + report["validation"]},
    )
    return result


def _process(symbol, now, fees, engine=regime):
    reference = store.get("sentinel_review", symbol, {})
    report = reference.get("latest")
    if (
        reference.get("error")
        or not report
        or len(report.get("validation", [])) != 2
        or (
            engine is ih_night
            and report["through"] > market_clock("CFFEX", now)["last_close_date"]
        )
        or twoday.due(
            "CFFEX", report["through"], market_clock("CFFEX", now)["last_close_date"]
        )
    ):
        return
    key = _target(report, fees, engine)
    state = store.get(_prefix(engine) + "_state", symbol, {})
    if state.get("target") == key and (
        not state.get("error") or state["retry"] > now.timestamp()
    ):
        return
    busy.add((engine, symbol))
    try:
        trial = store.get(_area(symbol, engine), key) or (
            build(report, now, fees)
            if engine is regime
            else build(report, now, fees, engine)
        )
        if store.get("sentinel_review", symbol) != reference or fees != _fees(engine):
            return
        old = store.get(_area(symbol, engine), state["id"]) if state.get("id") else None
        writes = []
        for side in regime.SIDES:
            result = trial[side]
            reactivated = engine is ih_night and state.get("id") != key
            if "tracking" not in result or reactivated:
                # Prior online observations can carry across a consecutive
                # refit of the same policy only. Never pool long/short returns.
                same = (
                    old
                    and old["fees"] == fees
                    and old["version"] == engine.VERSION
                    and old.get("sourceVersion") == trial.get("sourceVersion")
                    and twoday.next_date("CFFEX", old["through"]) == trial["through"]
                    and old[side]["rule"] == result["rule"]
                    and old[side].get("sizing") == result.get("sizing")
                )
                sequence = [key, side]
                if reactivated and old:
                    # Reverting to a cached fee/rule must not revive a past
                    # journal after a discontinuity (including A -> B -> A).
                    sequence.append(old[side]["tracking"])
                result["tracking"] = (
                    old[side]["tracking"] if same else _digest(sequence)
                )
            if result["passed"]:
                writes.append(
                    (
                        _prefix(engine) + "_qualified/" + symbol,
                        key + "/" + side,
                        {
                            "side": side,
                            "through": trial["through"],
                            "rule": result["rule"],
                            "trial": key,
                            "fees": fees,
                            "tracking": result["tracking"],
                        },
                    )
                )
        writes.extend(
            [
                (_area(symbol, engine), key, trial),
                (
                    _prefix(engine) + "_state",
                    symbol,
                    {"id": key, "target": key, "error": ""},
                ),
            ]
        )
        store.write_many(writes)
    except Exception as exc:
        log.exception("Unable to complete rolling evaluation for %s", symbol)
        msg = str(exc) if isinstance(exc, ValueError) else "滚动回测失败，等待重试"
        store.write(
            _prefix(engine) + "_state",
            symbol,
            {**state, "error": msg, "target": key, "retry": now.timestamp() + 900},
        )
    finally:
        busy.discard((engine, symbol))


def _month(symbol, now):
    """The session between two scheduled refits still needs an audited month."""
    day = market_clock("CFFEX", now)["last_close_date"]
    if not day:
        return
    known = store.get("swing_month", symbol, {})
    if known.get("day") == day and (
        not known.get("error") or now.timestamp() < known["retry"]
    ):
        return
    review = store.get("sentinel_review", symbol, {})
    report = review.get("latest") or {}
    if review.get("error") or report.get("through") == day or not report:
        return
    try:
        if symbol == "IH0":
            # The intervening close updates the gap budget, but never refits the rule.
            recent = swing_data.load(symbol, twoday.sessions("CFFEX", day, 90), now)
            result = {
                "day": day,
                "contract": recent[-1]["contract"],
                "gap95": ih_night.quantile(ih_night.prior_gaps(recent)),
            }
        else:
            record = data.history(symbol, [day], now)[0]
            result = {"day": day, "contract": record["contract"]}
    except Exception:
        log.exception("Previous month verification failed for %s", symbol)
        result = {
            "day": day,
            "error": "前日月份核验失败",
            "retry": now.timestamp() + 900,
        }
    store.write("swing_month", symbol, result)


def run(now, stop=None, engine=regime):
    if not lock.acquire(False):
        return
    try:
        if market_clock("CFFEX", now)["state"] != "closed":
            return
        try:
            fees = _fees(engine)
        except ValueError:
            return
        for symbol in ("IH0",) if engine is ih_night else data.SYMBOLS:
            if (stop and stop.is_set()) or not store.get("sentinel", "current", {}).get(
                "enabled"
            ):
                break
            if engine is ih_night and ih_source.refresh(now)["status"] != "verified":
                continue
            if engine in (swing, ih_night):
                _month(symbol, now)
            _process(symbol, now, fees, engine)
    finally:
        lock.release()


def worker(stop):
    while not stop.wait(20):
        try:
            run(datetime.now(ZONE), stop)
            run(datetime.now(ZONE), stop, resonance)
            run(datetime.now(ZONE), stop, risk)
            run(datetime.now(ZONE), stop, swing)
            run(datetime.now(ZONE), stop, ih_night)
        except Exception:
            log.exception("Rolling evaluation interrupted")


def _journal(symbol, side, engine=regime):
    return _prefix(engine) + "_live/" + symbol + "/" + side


def forward(rows, policy, valid, *, account=None, day="", engine=regime):
    selected = [r for r in rows if policy and r["tracking"] == policy["tracking"]]
    missed = sum(r["missed"] for r in selected)
    filled = [r for r in selected if not r["missed"]]
    stats = (
        regime.metrics(filled)
        if account is None
        else (swing if engine is ih_night else engine).metrics(filled)
    )
    daily = {}
    for r in filled:
        k = r["exitTime" if engine is ih_night else "time"][:10]
        daily[k] = daily.get(k, 0.0) + r["stress"]
    days = len(daily)
    good = sum(n > 0 for n in daily.values())
    active = bool(
        valid
        and policy
        and policy["passed"]
        and not missed
        and days >= 5
        and good * 5 >= days * 3
        and stats["samples"] >= 30
        and stats["stress"] > 0
        and sum(r["stress"] for r in filled[-10:]) > 0
    )
    if engine is ih_night:
        complete = all(r.get("stressMarks") for r in filled)
        if complete:
            stats.update(ih_night.stress_metrics(filled))
        active = (
            active
            and complete
            and not stats["overBudget"]
            and stats["exBest3"] > 0
            and stats["exBest3"] >= max(stats["drawdown"], stats["trimDrawdown"])
            and stats["stress"] >= stats["stressDrawdown"]
            and max(stats["stressDdPct"], stats["trimDdPct"]) < 100 * risk.LIMIT
        )
    status = {}
    if account is not None:
        active = (
            active
            and not risk.blocked(account, day)
            and stats["ddPct"] < risk.LIMIT * 100
            and stats["net"] >= stats["drawdown"]
        )
        status = {
            **account,
            "blockedUntil": account["blockedUntil"]
            if day <= account["blockedUntil"]
            else "",
        }
    return {
        **status,
        "stats": stats,
        "days": days,
        "missed": missed,
        "active": active,
        "good": good,
        "recentStress": round(sum(r["stress"] for r in filled[-10:]), 8),
    }


def _context(item, clock, extras=(), engine=regime):
    symbol = item["symbol"]
    state = store.get(_prefix(engine) + "_state", symbol, {})
    trial = store.get(_area(symbol, engine), state["id"]) if state.get("id") else None
    reference = store.get("sentinel_review", symbol, {})
    report = reference.get("latest")
    error = (
        reference.get("error")
        or item.get("audit", {}).get("error")
        or state.get("error", "")
    )
    try:
        fees = _fees(engine)
    except ValueError as exc:
        fees = (
            trial["fees"]
            if trial
            else (swing_cost.DEFAULT if engine in (swing, ih_night) else regime.DEFAULT)
        )
        error = str(exc)
    source = ih_source.status(datetime.now(ZONE)) if engine is ih_night else None
    if source and source["status"] != "verified":
        error = error or source["error"] or "公开规则待核验"
    gap95 = None
    if engine is ih_night and trial:
        gap95 = trial.get("gap95")
        if clock["last_close_date"] > trial["through"]:
            update = store.get("swing_month", symbol, {})
            if (
                update.get("day") != clock["last_close_date"]
                or "gap95" not in update
                or update.get("error")
            ):
                error = error or "等待前日合约和跳空风险核验"
            else:
                gap95 = update["gap95"]
    current = bool(
        not error
        and trial
        and report
        and trial["id"] == _target(report, fees, engine)
        and (
            engine is not ih_night
            or (
                trial["through"] == report["through"] <= clock["last_close_date"]
                and trial.get("sourceVersion") == ih_source.VERSION
                and trial.get("version") == ih_night.VERSION
            )
        )
        and not twoday.due("CFFEX", trial["through"], clock["last_close_date"])
    )
    live = {}
    for side in regime.SIDES:
        area = _journal(symbol, side, engine)
        rows = store.recent(area, 100)[::-1] if trial else []
        rows.extend(r for a, _, r in extras if a == area)
        options = {}
        if engine in (risk, swing, ih_night):
            options = {
                "account": item.get(_prefix(engine) + "_books", {}).get(
                    side, risk.book()
                ),
                "day": clock.get("local_date", clock["last_close_date"]),
                "engine": engine,
            }
        live[side] = forward(rows[-100:], trial and trial[side], current, **options)
    return {
        "error": error,
        "fees": fees,
        "current": current,
        "busy": (engine, symbol) in busy,
        **({"source": source, "gap95": gap95} if source else {}),
        "latest": trial,
        "forward": live,
        "market": "等待行情",
        "signal": "flat",
        "reason": "等待有效滚动检验",
    }


def _features(bars):
    if len(bars) < 20:
        return None
    groups = regime.intraday._segments(bars[-20:])
    return regime.features(groups[-1])


def summary(item, clock, mode):
    if item["symbol"] not in data.SYMBOLS:
        return None
    state = _context(item, clock)
    trial = state["latest"]
    if not state["current"]:
        state["reason"] = state["error"] or "等待有效滚动检验，暂停方向提醒"
        return state
    f = _features(item["bars"])
    regimes = [regime.market(f, trial[side]["rule"]) for side in regime.SIDES]
    state["market"] = (
        regimes[0]
        if regimes[0] == regimes[1]
        else f"多头判定{regimes[0]} · 空头判定{regimes[1]}"
    )
    if mode != "live":
        state["reason"] = "非有效预测时段，仅展示最近行情分类"
        return state
    last = item.get("regime_last")
    if (
        not last
        or last["time"] != item["bars"][-1]["time"]
        or last["trial"] != trial["id"]
    ):
        state["reason"] = "等待下一次五分钟判断"
        return state
    state["reason"] = last["reason"]
    if last["promoted"] and state["forward"][last["side"]]["active"]:
        state["signal"] = last["side"]
    return state


def _parse(stamp):
    return datetime.fromisoformat(stamp).replace(tzinfo=ZONE)


def _settle(state, item, now, valid):
    pending = item.get("regime_pending")
    if not pending:
        return
    due = _parse(pending["due"])
    if now < due:
        return
    q = item["quote"]
    expired = now > due + timedelta(seconds=30)
    if not expired and (not valid or not q or _parse(q["time"]) < due):
        return
    row = {**pending, "missed": expired}
    if not expired:
        row.update(
            regime.trade(
                pending["side"],
                pending["entry"],
                q["price"],
                pending["time"],
                pending["kind"],
                pending["pricing"],
            )
        )
        row["settled"] = q["time"]
    area = _journal(item["symbol"], pending["side"])
    state.setdefault("_journal", []).append((area, pending["time"], row))
    item.pop("regime_pending")


def evaluate(state, item, now, clock, mode, valid):
    """Only this path may originate a direction notification. Always paper first."""
    if item["symbol"] not in data.SYMBOLS:
        return None
    _settle(state, item, now, valid)
    if mode != "live" or item.get("regime_pending") or not valid:
        return None
    stamp = item["bars"][-1]["time"]
    at = _parse(stamp)
    if (
        at.minute % 5
        or not timedelta(0) <= now - at <= timedelta(seconds=25)
        or item.get("regime_last", {}).get("time", "") >= stamp
    ):
        return None
    context = _context(item, clock, state.get("_journal", []))
    if not context["current"]:
        return None
    trial = context["latest"]
    last = {
        "trial": trial["id"],
        "time": stamp,
        "side": "flat",
        "promoted": False,
        "reason": "尚未出现回调或反转确认",
    }
    item["regime_last"] = last
    f = _features(item["bars"])
    for side in regime.SIDES:
        policy = trial[side]
        kind = regime.decision(f, side, policy["rule"])
        if not kind:
            continue
        promoted = context["forward"][side]["active"]
        direction = "偏多" if side == "long" else "偏空"
        reason = (
            kind
            + " · "
            + direction
            + (" · 已通过验证" if promoted else " · 模拟观察，未启用")
        )
        last.update(side=side, promoted=promoted, reason=reason)
        item["regime_pending"] = {
            **last,
            "kind": kind,
            "tracking": policy["tracking"],
            "pricing": trial["fees"],
            "entry": item["quote"]["price"],
            "quote_time": item["quote"]["time"],
            "due": (at + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S"),
        }
        if promoted:
            return side, reason
        break
    return None
