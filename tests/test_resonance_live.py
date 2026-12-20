"""Integration tests use only synthetic sessions, policies and journals."""

from datetime import datetime, timedelta

import pytest

from quant import (
    regime,
    risk,
    sentinel,
    store,
)
from quant import regime_service as svc
from quant import resonance as model
from quant import resonance_live as live

NOW = datetime.fromisoformat("2026-12-21T10:30:03+08:00")
CLOCK = {"last_close_date": "2026-12-18", "state": "open", "local_date": "2026-12-21"}
SYMBOL = "IH0"


@pytest.fixture()
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "paper.sqlite")
    store.init()
    r = {
        "id": "source",
        "through": CLOCK["last_close_date"],
        "validation": [{}, {}],
        "symbol": SYMBOL,
    }
    store.write("sentinel_review", SYMBOL, {"latest": r, "error": ""})
    store.write("sentinel", "current", {"enabled": True})

    def generate(report, now, fees, engine):
        suffix = "/flow" if engine is risk else ""
        return {
            "id": svc._target(report, fees, engine),
            "fees": fees,
            "version": engine.VERSION,
            "through": report["through"],
            "long": {"rule": "trend-2-15-1-60" + suffix, "passed": True},
            "short": {"rule": "trend-3-35-2-30" + suffix, "passed": False},
        }

    monkeypatch.setattr(svc, "build", generate)
    svc.run(NOW - timedelta(days=1), engine=model)
    item = sentinel.empty(SYMBOL)
    start = NOW.replace(hour=9, minute=30, second=0)
    bars = []
    for i in range(1, 61):
        price = 4000 + 0.2 * i
        if i == 59:
            price -= 1.2
        bars.append(
            {
                "time": sentinel.timestamp(start + timedelta(minutes=i)),
                "open": price - 0.2,
                "high": price + 0.4,
                "low": price - 0.6,
                "close": price,
                "volume": 100,
                "oi": 4000,
            }
        )
    item.update(
        bars=bars,
        last_poll=sentinel.timestamp(NOW),
        quote={
            "price": 4012,
            "time": sentinel.timestamp(NOW),
            "contract": "IH2703",
            "bid": 4011.8,
            "ask": 4012.2,
        },
        analysis={
            "ready": True,
            "side": "flat",
            "reason": "对照",
            "score": 0,
            "levels": [],
        },
    )
    return item, {
        "enabled": True,
        "notify": False,
        "notice_error": "",
        "last_scan": None,
        "contracts": {SYMBOL: item},
        "events": [],
    }


def qualify(item, engine=model):
    policy = svc._context(item, CLOCK, engine=engine)["latest"]["long"]
    area = svc._journal(SYMBOL, "long", engine)
    rows = []
    for i in range(30):
        ts = sentinel.timestamp(NOW - timedelta(days=7 - i // 6, minutes=-5 * (i % 6)))
        trade = regime.trade("long", 4000, 4010, ts, "共振回调", regime.DEFAULT)
        if engine is risk:
            trade = risk.post(risk.book(), {**trade, "multiplier": 300, "worst": -2}, 1)
        rows.append(
            (area, ts, {**trade, "tracking": policy["tracking"], "missed": False})
        )
    store.write_many(rows)


def test_new_strategy_requires_new_evidence_and_records_exits(setup):
    item, state = setup
    assert live.evaluate(state, item, NOW, CLOCK, "live", True) is None
    p = item["multi_pending"]["long"]
    assert not p["promoted"] and p["due"].endswith("11:30:00")
    assert live.summary(item, CLOCK, "live")["signal"] == "flat"
    t = NOW + timedelta(seconds=10)
    item["quote"].update(price=p["target"] + 1, time=sentinel.timestamp(t))
    assert live.evaluate(state, item, t, CLOCK, "live", True) is None
    assert not item["multi_pending"]
    area, _, r = state["_journal"][0]
    assert (
        area == "multi_live/IH0/long"
        and r["exit"] == p["target"]
        and r["exitReason"] == "目标止盈"
    )
    assert r["net"] == pytest.approx(r["gross"] - r["fees"] - r["slippage"])


def test_retired_multi_cannot_emit_even_with_full_evidence(setup, monkeypatch):
    item, state = setup
    qualify(item)
    monkeypatch.setattr(sentinel, "now_local", lambda: NOW)
    for _ in range(2):
        sentinel.evaluate(state, item, NOW, CLOCK)
    assert not state["events"]
    row = sentinel.view(state)["contracts"][0]
    assert not row["side"] and row["multi"]["signal"] == "flat"
    assert (
        row["regime"]["signal"] == "flat"
        and not row["multi"]["positions"][0]["promoted"]
    )
    t = NOW + timedelta(seconds=10)
    item["quote"].update(price=3900, time=sentinel.timestamp(t))
    live.evaluate(state, item, t, CLOCK, "live", True)
    assert state["_journal"][0][2]["exit"] == 3900
    assert live.summary(item, CLOCK, "live")["signal"] == "flat"


@pytest.mark.parametrize(
    "fault",
    ["late", "stale", "audit", "disable", "changed_fee", "no_history", "negative"],
)
def test_no_alert_under_fault(setup, fault):
    item, state = setup
    qualify(item)
    clock, now, mode = CLOCK, NOW, "live"
    if fault == "late":
        now += timedelta(seconds=26)
    if fault == "stale":
        clock = {"last_close_date": "2026-12-22"}
    if fault == "audit":
        item["audit"] = {"error": "日线冲突"}
    if fault == "disable":
        mode = "off"
    if fault == "changed_fee":
        (store.DB.parent / "regime-fees.json").write_text(
            '{"open":1,"close":3,"slip":1}'
        )
    if fault == "no_history":
        item["bars"] = item["bars"][1:]
    if fault == "negative":
        x = store.recent("multi_trials/" + SYMBOL, 1)[0]
        x["long"]["passed"] = False
        store.write("multi_trials/" + SYMBOL, x["id"], x)
    assert live.evaluate(state, item, now, clock, mode, True) is None
    assert not item["multi_pending"].get("long", {}).get("promoted")


@pytest.mark.parametrize("reason", ["network", "roll"])
def test_gap_or_roll_is_missed_not_filled(setup, reason):
    item, state = setup
    live.evaluate(state, item, NOW, CLOCK, "live", True)
    now = NOW + timedelta(seconds=40 if reason == "network" else 10)
    item["quote"].update(price=4300, contract="IH2704", time=sentinel.timestamp(now))
    live.evaluate(state, item, now, CLOCK, "risk", reason != "network")
    row = state["_journal"][0][2]
    assert row["missed"] and "net" not in row and not item["multi_pending"]


def test_early_entry_bar_extrema_cannot_retroactively_move_stop(setup):
    item, state = setup
    live.evaluate(state, item, NOW, CLOCK, "live", True)
    p = item["multi_pending"]["long"]
    entry_stop = p["stop"]
    for i in range(1, 13):
        t = NOW + timedelta(seconds=10 * i)
        item["quote"].update(time=sentinel.timestamp(t), price=4013)
        if i % 6 == 0:
            item["bars"].append(
                {
                    **item["bars"][-1],
                    "time": sentinel.timestamp(t.replace(second=0)),
                    "high": 4100 if i == 6 else 4014.4,
                    "low": 4012,
                    "open": 4012,
                    "close": 4013,
                }
            )
        live.evaluate(state, item, t, CLOCK, "live", True)
        if i == 6:
            assert p["peak"] == 0 and p["stop"] == entry_stop
    assert 0 < p["peak"] < 3 and p["stop"] > entry_stop


def test_retired_risk_only_records_actual_lots(setup, monkeypatch):
    item, state = setup
    svc.run(NOW - timedelta(days=1), engine=risk)
    qualify(item, risk)
    monkeypatch.setattr(sentinel, "now_local", lambda: NOW)
    for _ in range(2):
        sentinel.evaluate(state, item, NOW, CLOCK)
    assert not state["events"]
    row = sentinel.view(state)["contracts"][0]
    assert not row["side"] and row["risk"]["signal"] == "flat"
    assert not row["risk"]["forward"]["long"]["active"]
    assert row["risk"]["positions"][0]["lots"] == 4
    assert not row["multi"]["forward"]["long"]["active"]
    p = item["risk_pending"]["long"]
    t = NOW + timedelta(seconds=10)
    item["quote"].update(price=p["target"], time=sentinel.timestamp(t))
    live.evaluate(state, item, t, CLOCK, "live", True, risk)
    area, _, fill = state["_journal"][-1]
    assert area == "risk_live/IH0/long" and fill["lots"] == 4
    assert fill["gross"] == pytest.approx((p["target"] - p["entry"]) * 1200)
    assert not item["risk_pending"] and fill["net"] > 0
    assert live.summary(item, CLOCK, "live", risk)["signal"] == "flat"


@pytest.mark.parametrize(
    "fault",
    [
        "unqualified",
        "account",
        "missed",
        "halted",
        "fees",
        "conflict",
        "stale",
        "orphan",
        "old",
        "thin",
        "stale_quote",
    ],
)
def test_historical_and_live_risk_gates_are_mandatory(setup, fault):
    item, state = setup
    svc.run(NOW - timedelta(days=1), engine=risk)
    clock = CLOCK
    qualify(item, model if fault == "old" else risk)
    if fault == "unqualified":
        trial = store.recent("risk_trials/" + SYMBOL, 1)[0]
        trial["long"]["passed"] = False
        store.write("risk_trials/" + SYMBOL, trial["id"], trial)
    if fault == "account":
        item["risk_books"] = {"long": dict(risk.book(), blockedUntil="2026-12-21")}
    if fault == "halted":
        item["risk_books"] = {"long": dict(risk.book(), halted=True)}
    if fault == "missed":
        area = svc._journal(SYMBOL, "long", risk)
        r = store.recent(area, 1)[0]
        store.write(area, "miss", dict(r, missed=True))
    if fault == "fees":
        (store.DB.parent / "regime-fees.json").write_text(
            '{"open":1,"close":3,"slip":1}'
        )
    if fault == "conflict":
        item["audit"] = {"error": "行情冲突"}
    if fault == "stale":
        clock = dict(CLOCK, last_close_date="2026-12-22")
    if fault == "orphan":
        store.delete("sentinel_review", SYMBOL)
    if fault == "thin":
        item["bars"][-1]["volume"] = 1
        for bar in item["bars"][-5:-1]:
            bar["volume"] = 1
    assert (
        live.evaluate(state, item, NOW, clock, "live", fault != "stale_quote", risk)
        is None
    )
    assert not item["risk_pending"].get("long", {}).get("promoted")
    if fault in ("halted", "account", "thin", "stale_quote"):
        assert not item["risk_pending"]


def test_circuit_breaker_survives_persistence_and_does_not_change_other_side(setup):
    item, state = setup
    svc.run(NOW - timedelta(days=1), engine=risk)
    item["risk_books"] = {"long": dict(risk.book(), streak=2), "short": risk.book()}
    live.evaluate(state, item, NOW, CLOCK, "live", True, risk)
    p = item["risk_pending"]["long"]
    assert p["lots"] == 2
    t = NOW + timedelta(seconds=10)
    item["quote"].update(price=p["stop"], time=sentinel.timestamp(t))
    live.evaluate(state, item, t, CLOCK, "live", True, risk)
    sentinel.save(state)
    saved = sentinel.read()["contracts"][SYMBOL]
    assert saved["risk_books"]["long"]["blockedUntil"] == "2026-12-22"
    assert saved["risk_books"]["short"] == risk.book()
    assert store.recent("risk_live/IH0/long", 1)[0]["breaker"]
    assert (
        live.summary(saved, dict(CLOCK, local_date="2026-12-23"), "live", risk)[
            "forward"
        ]["long"]["blockedUntil"]
        == ""
    )
