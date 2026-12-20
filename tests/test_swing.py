"""Offline timing, roll integrity, sizing, cost and admission invariants."""

from datetime import datetime, timedelta

import pytest

from quant import regime_service as svc
from quant import (
    risk,
    sentinel,
    store,
    swing,
    swing_cost,
    swing_data,
    swing_live,
    twoday,
)

FEES = swing_cost.DEFAULT
NIGHT_RULE = "longnight-trend-0-6"


def bar(day, index, price=4000):
    stamp = datetime.fromisoformat(day + " 09:30:00") + timedelta(
        minutes=index + (90 if index > 120 else 0)
    )
    return {
        "time": stamp.isoformat(" "),
        "open": price,
        "close": price,
        "high": price + 0.2,
        "low": price - 0.2,
        "volume": 10,
        "oi": 1000,
    }


def position(key=NIGHT_RULE, side="long", day="2026-12-18", code="IF2703", atr=2):
    return swing.position(
        {"time": day + " 10:30:00", "atr": atr}, side, key, 4000, code, FEES, 300
    )


def day(date, code, price):
    return {
        "day": date,
        "contract": code,
        "bars": [bar(date, i, price) for i in range(1, 241)],
        "previous": {},
        "expiry": swing_data.expiry(code),
    }


def test_same_month_on_both_legs_even_after_two_rolls():
    before = day("2026-12-15", "IF2612", 4000)
    current = day("2026-12-16", "IF2701", 4190)
    after = day("2026-12-17", "IF2703", 4500)
    current["previous"]["IF2612"] = day(current["day"], "IF2612", 4000)["bars"]
    after["previous"]["IF2612"] = day(after["day"], "IF2612", 4001)["bars"]
    after["previous"]["IF2701"] = day(after["day"], "IF2701", 4190)["bars"]
    current["previous"]["IF2612"][0].update(open=3999, low=3999)
    rows = swing.tapes(
        [before, current, after], FEES, 300, {"long": [NIGHT_RULE], "short": []}
    )["long"][NIGHT_RULE]
    assert len(rows) == 1
    r = rows[0]
    assert (r["contract"], r["entry"], r["exit"]) == ("IF2612", 4000, 4001)
    assert r["overnight"] and r["exitTime"] == "2026-12-17 10:25:00"
    after["previous"].clear()
    with pytest.raises(ValueError, match="原月份"):
        swing.tapes(
            [before, current, after], FEES, 300, {"long": [NIGHT_RULE], "short": []}
        )


@pytest.mark.parametrize(("side", "gap"), [("long", 3800), ("short", 4200)])
def test_adverse_gap_is_charged_at_open_with_historical_rate(side, gap):
    p = position(side=side)
    r = swing._path(p, [[bar("2026-12-18", 240)], [bar("2026-12-21", 1, gap)]], FEES)
    assert r["exit"] == gap and r["exitReason"] == "跳空止损" and r["overnight"]
    assert r["stress"] < r["net"] < -60000
    assert (
        r["closeFee"] == swing_cost.fill(side, 4000, gap, True, FEES, 300)["closeFee"]
    )
    assert swing.metrics([r])["drawdown"] >= 60000


def test_same_day_stop_purged_on_scheduled_boundary():
    candle = bar("2026-12-18", 66)
    candle.update(high=4040, low=3960)
    r = swing._path(position(), [[candle]], FEES)
    assert r["exit"] == 3988 and not r["overnight"]
    assert r["closeFee"] == pytest.approx((3988 - 0.2) * 300 * 2.99 / 10000)
    assert not swing.window([r], ["2026-12-18"])
    assert swing.window([r], ["2026-12-18", "2026-12-21"]) == [r]


def test_no_trade_over_expiry_or_holdout_overlap():
    with pytest.raises(ValueError, match="交割"):
        position(code="IF2612")
    with pytest.raises(ValueError, match="冻结"):
        swing.validate(
            {"end": "2026-12-17"}, [{"day": "2026-12-17"}, {"day": "2026-12-18"}]
        )
    with pytest.raises(ValueError, match="三年"):
        swing.walk([], FEES, "IF0")


def test_intraday_exit_includes_lunch_and_prior_close_trail():
    p = position("day-trend-0-6")
    assert p["due"] == "2026-12-18 14:55:00"
    swing.ratchet(p, 4015)
    assert p["stop"] == 4003
    swing.ratchet(p, 4005)
    assert p["stop"] == 4003
    row = swing._path(p, [[bar("2026-12-18", 235, 4016)]], FEES)
    assert row["exitReason"] == "到期平仓" and not row["overnight"]


def test_research_never_masks_losses_when_one_lot_exceeds_budget():
    p = position(atr=20)
    assert p["overBudget"] and p["dynamicLots"] == 1
    row = swing.settle(p, 3850, "2026-12-21 09:31:00", "跳空止损", FEES)
    stats = swing.pair([row] * 12)
    assert stats["dynamic"] == stats["fixed"]
    assert stats["fixed"]["ddPct"] > 2
    assert stats["fixed"]["samples"] == stats["fixed"]["overBudget"] == 12
    q = position()
    assert q["dynamicLots"] == 2
    swing.mark(q, -200)
    row = swing.settle(q, 4010, "2026-12-21 10:25:00", "到期平仓", FEES)
    scaled = swing.scale(row, 2)
    assert scaled["net"] == pytest.approx(2 * row["net"])
    assert scaled["time"] == row["time"] and scaled["exitTime"] == row["exitTime"]
    assert not swing.better(swing.pair([row]))


@pytest.mark.parametrize(
    "fault",
    [
        "dd",
        "coverage",
        "fold",
        "daily",
        "missing",
        "overnight",
        "concentrated",
        "sizing",
    ],
)
def test_gates_are_conjunctive(fault):
    stats = {
        "samples": 150,
        "net": 2000,
        "stress": 1000,
        "drawdown": 1000,
        "ddPct": 1,
        "exBest3": 100,
        "overnights": 100,
    }
    m = {
        "train": {"fixed": dict(stats)},
        "roll": {"fixed": dict(stats)},
        "stressPositive": 6,
        "family": "night",
        "sizing": "fixed",
        "folds": [{"stats": {"fixed": dict(stats)}} for i in range(8)],
    }
    rows = [{"stress": 400}]
    pair = {"fixed": dict(stats, samples=1, overnights=1)}
    assert not swing.failures(m, rows, pair)
    if fault == "dd":
        m["roll"]["fixed"]["ddPct"] = 2
    if fault == "coverage":
        m["train"]["fixed"]["net"] = 500
    if fault == "fold":
        m["folds"][1]["stats"]["fixed"]["samples"] = 9
    if fault == "daily":
        rows[0]["stress"] = -1
    if fault == "missing":
        pair["fixed"]["samples"] = 0
    if fault == "overnight":
        pair["fixed"]["overnights"] = 0
    if fault == "concentrated":
        m["roll"]["fixed"]["exBest3"] = -100
    if fault == "sizing":
        m["sizing"] = "dynamic"
        for p in [m["train"], m["roll"], pair, *[f["stats"] for f in m["folds"]]]:
            p["dynamic"] = dict(p["fixed"], net=3000, stress=2000, drawdown=1600)
    assert swing.failures(m, rows, pair)


def test_measured_gap_excludes_only_closed_exchange_time():
    parse = svc._parse
    assert (
        swing_live.trading_seconds(
            parse("2026-12-18 11:29:55"), parse("2026-12-18 13:00:03")
        )
        == 8
    )
    assert (
        swing_live.trading_seconds(
            parse("2026-12-18 14:59:51"), parse("2026-12-21 09:30:04")
        )
        == 13
    )
    assert (
        swing_live.trading_seconds(
            parse("2026-12-18 14:59:51"), parse("2026-12-21 09:31:04")
        )
        > 35
    )


def test_overnight_tracking_never_closes_on_new_main():
    p = position()
    p.update(
        pricing=FEES,
        issued=p["time"],
        lastQuote="2026-12-18 14:59:54",
        trial="1",
        tracking="1",
        promoted=False,
        size=1,
    )
    now = svc._parse("2026-12-21 09:30:04")
    state = {"enabled": True}
    item = {
        "symbol": "IF0",
        "swing_pending": {"long": p},
        "swing_books": {"long": risk.book()},
        "quote": {"contract": "IF2706", "price": 3700, "time": "2026-12-21 09:30:04"},
    }
    swing_live._track(state, item, "long", p, now, True)
    assert item["swing_pending"] and "_journal" not in state
    item["_dated"] = {"IF2703": dict(item["quote"], contract="IF2703", price=3980)}
    swing_live._track(state, item, "long", p, now, True)
    r = state["_journal"][0][-1]
    assert r["exit"] == 3980 and r["overnight"] and r["contract"] == "IF2703"
    assert not item["swing_pending"]


@pytest.fixture
def live_book(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "paper.db")
    store.init()
    now = svc._parse("2026-12-21 10:30:03")
    monkeypatch.setattr(sentinel, "now_local", lambda: now)
    clock = svc.market_clock("CFFEX", now)
    source = {
        "symbol": "IF0",
        "id": "new",
        "through": "2026-12-18",
        "validation": [{}, {}],
    }
    store.write("sentinel_review", "IF0", {"latest": source})
    ident = svc._target(source, FEES, swing)
    policy = {"rule": NIGHT_RULE, "tracking": "a", "sizing": "fixed", "passed": True}
    model = {
        "id": ident,
        "version": swing.VERSION,
        "symbol": "IF0",
        "fees": FEES,
        "through": source["through"],
        "multiplier": 300,
        "long": policy,
        "short": dict(policy, tracking="b", passed=False),
    }
    store.write("swing_state", "IF0", {"id": ident, "error": ""})
    store.write("swing_trials/IF0", ident, model)
    area = svc._journal("IF0", "long", swing)
    records = []
    for d in twoday.sessions("CFFEX", "2026-12-17", 30):
        p = position("day-trend-0-6", day=d)
        swing.mark(p, -400)
        r = swing.settle(p, 4020, d + " 14:55:00", "到期平仓", FEES)
        records.append((area, r["time"], dict(r, tracking="a", missed=False)))
    store.write_many(records)
    item = sentinel.empty("IF0")
    state = {
        "enabled": True,
        "notify": False,
        "events": [],
        "contracts": {"IF0": item},
        "last_scan": None,
        "notice_error": "",
    }
    bars = [bar("2026-12-21", i) for i in range(1, 61)]
    bars[0].update(open=3998, low=3998)
    quote = {
        "time": sentinel.timestamp(now),
        "contract": "IF2703",
        "price": 4000,
        "bid": 3999.8,
        "ask": 4000.2,
    }
    item.update(
        quote=quote,
        last_poll=quote["time"],
        bars=bars,
        analysis={
            "ready": True,
            "reason": "测试",
            "score": 0,
            "side": "flat",
            "levels": [],
        },
        audit={"days": [{"day": "2026-12-18", "contract": "IF2703"}], "error": ""},
    )
    return item, state, now, clock, model


def test_only_qualified_swing_enters_once_and_stops_on_outage(live_book):
    item, state, now, clock, _ = live_book
    for _ in range(2):
        sentinel.evaluate(state, item, now, clock)
    assert [e["kind"] for e in state["events"]] == ["long"]
    view = sentinel.view(state)["contracts"][0]
    assert view["side"] == view["swing"]["signal"] == "long"
    assert not view["risk"]["forward"]["long"]["active"]
    assert view["swing"]["positions"][0]["lots"] == 1
    swing_live.evaluate(state, item, now + timedelta(seconds=40), clock, "risk", False)
    assert state["_journal"][-1][-1]["missed"] and not item["swing_pending"]


@pytest.mark.parametrize(
    "fault",
    [
        "changed_rule",
        "stale",
        "audit",
        "changed_fee",
        "no_month",
        "late",
        "breaker",
        "halt",
        "budget",
        "failed",
        "disabled",
    ],
)
def test_live_gate_failures(live_book, fault):
    item, state, now, clock, trial = live_book
    if fault == "changed_rule":
        trial["long"]["tracking"] = "new"
    if fault == "failed":
        trial["long"]["passed"] = False
    if fault == "audit":
        item["audit"]["error"] = "报价冲突"
    if fault == "no_month":
        item["quote"]["contract"] = "IF2706"
    if fault == "stale":
        clock["last_close_date"] = "2026-12-22"
    if fault == "late":
        now += timedelta(seconds=26)
    if fault == "disabled":
        state["enabled"] = False
    if fault == "changed_fee":
        (store.DB.parent / "swing-fees.json").write_text('{"overnight":0.99}')
    account = risk.book()
    if fault == "breaker":
        account["blockedUntil"] = "2026-12-21"
    if fault == "halt":
        account["halted"] = True
    if fault == "budget":
        account["equity"] = 4_900_100
    item["swing_books"] = {"long": account}
    store.write("swing_trials/IF0", trial["id"], trial)
    sentinel.evaluate(state, item, now, clock)
    assert not any(r["kind"] in swing.SIDES for r in state["events"])
    assert not item.get("swing_pending", {}).get("long", {}).get("promoted")


def test_overnight_loss_streak_pauses_after_exit_date(live_book):
    item, state, now, clock, _ = live_book
    item["swing_books"] = {"long": dict(risk.book(), streak=2)}
    swing_live.evaluate(state, item, now, clock, "live", True)
    p = item["swing_pending"]["long"]
    p["lastQuote"] = "2026-12-21 14:59:57"
    new = svc._parse("2026-12-22 09:30:02")
    item["quote"].update(time=sentinel.timestamp(new), price=p["stop"] - 2)
    swing_live.evaluate(state, item, new, clock, "warm", True)
    assert state["_journal"][-1][-1]["overnight"]
    assert item["swing_books"]["long"]["blockedUntil"] == "2026-12-23"
