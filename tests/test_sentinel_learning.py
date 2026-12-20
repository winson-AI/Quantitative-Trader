"""Automatic trials, report identity, and observation-only live gating."""

from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from quant import sentinel as s
from quant import sentinel_learning as learn
from quant import signal_fit, store, twoday

NOW = datetime.fromisoformat("2026-12-20T12:00:00+08:00")
SYMBOL = "IH0"


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "state.sqlite")
    store.init()
    store.write("sentinel", "current", {"enabled": True})


def report(symbol=SYMBOL, through="2026-12-18", key="one"):
    entry = {
        "symbol": symbol,
        "id": key,
        "validation": [{}, {}],
        "through": through,
        "dates": twoday.sessions("CFFEX", through),
        "cost": 1,
    }
    store.write("sentinel_review", symbol, {"latest": entry, "error": ""})
    return entry


def trial(report, now, accepted=False):
    return {
        "id": learn._identifier(report),
        "report_id": report["id"],
        "rule": "strong75",
        "accepted": accepted,
        "blocked": [] if accepted else ["long"],
        "cost": 1,
        "version": signal_fit.VERSION,
        "through": report["through"],
        "label": "强信号",
        "test": {"after": {"net": 3, "samples": 12}},
    }


def test_cadence_offline_and_retry_isolated(monkeypatch):
    a = report()
    report("IF0")

    def flaky(r, now):
        if r == a and now < NOW + timedelta(seconds=899):
            raise ValueError("缺少历史")
        return trial(r, now)

    fit = Mock(side_effect=flaky)
    monkeypatch.setattr(learn, "_fit", fit)
    learn.run(NOW.replace(day=21, hour=10))
    assert fit.call_count == 0
    learn.run(NOW)
    assert fit.call_count == 2 and learn.summary("IF0", 1)["current"]
    assert learn.summary(SYMBOL, 1)["error"] == "缺少历史"
    learn.run(NOW + timedelta(seconds=899))
    assert fit.call_count == 2
    learn.run(NOW + timedelta(seconds=900))
    learn.run(NOW + timedelta(seconds=950))
    assert fit.call_count == 3 and learn.summary(SYMBOL, 1)["current"]
    experience = store.recent("learning_experience/" + SYMBOL, 1)[0]
    assert experience["approved_rule"] is None and experience["blocked"] == ["long"]
    assert len(store.items(learn._area(SYMBOL))) == 1
    assert not learn.summary(SYMBOL, 2)["current"]


def test_disable_and_failed_report_skip(monkeypatch):
    r = report()
    fit = Mock(side_effect=trial)
    monkeypatch.setattr(learn, "_fit", fit)
    store.write("sentinel", "current", {"enabled": False})
    learn.run(NOW)
    store.write("sentinel", "current", {"enabled": True})
    store.write("sentinel_review", SYMBOL, {"latest": r, "error": "冲突"})
    learn.run(NOW)
    fit.assert_not_called()


def test_changed_data_mid_fit_cannot_publish(monkeypatch):
    report()

    def replacement(r, now):
        report(key="revised")
        return trial(r, now)

    monkeypatch.setattr(learn, "_fit", replacement)
    learn.run(NOW)
    assert not learn.summary(SYMBOL, 1)["latest"]


def test_frozen_before_test_and_reused_after_correction(monkeypatch):
    r = report()
    dates = twoday.sessions("CFFEX", r["through"], 60)
    days = [{"day": d, "contract": "IH2612", "bars": [d]} for d in dates[:-2]]
    monkeypatch.setattr(learn.data, "history", lambda sym, ds, now: days)

    def select(bars, ds, cost):
        assert bars == dates[:46] and ds == dates[:46]
        return {"rule": "range"}

    choose = Mock(side_effect=select)
    monkeypatch.setattr(learn.fit, "select", choose)
    with pytest.raises(ValueError, match="480"):
        learn._fit(r, NOW)
    assert len(store.items("learning_frozen")) == 1
    store.write(
        "learning_input", SYMBOL, {"id": r["id"], "bars": [], "digest": "corrupt"}
    )
    with pytest.raises(ValueError, match="指纹"):
        learn._fit(r, NOW)
    assert choose.call_count == 1


def calls():
    rows = []
    for i in range(24):
        stamp = f"2026-12-{21 + i // 12} 10:{i % 12 * 5:02}:00"
        ok = i % 2 == 0
        rows.append(
            {
                "status": "已复核",
                "experiment": "exp",
                "time": stamp,
                "matched": ok,
                "cost": 1,
                "side": "short",
                "net": 2 if ok else -3,
            }
        )
    return rows[::-1]


def test_candidate_needs_real_forward_results():
    candidate = {"accepted": True, "id": "exp"}
    rows = calls()
    observed, ok = learn._forward(candidate, rows)
    assert observed["samples"] == 12 and observed["before"]["samples"] == 24 and ok
    assert not learn._forward(candidate, rows[:12])[1]
    assert not learn._forward(
        candidate, [dict(r, time="2026-12-21 09:51:00") for r in rows]
    )[1]
    assert not learn._forward(candidate, [dict(rows[1], status="漏评"), *rows])[1]
    assert not learn._forward(
        candidate, [dict(r, net=0.2) if r["matched"] else r for r in rows]
    )[1]
    assert not learn._forward(dict(candidate, accepted=False), rows)[1]
    assert not learn._forward(dict(candidate, id="unrelated"), rows)[1]


def test_only_identical_consecutive_qualified_trials_share_forward_results(monkeypatch):
    report()
    monkeypatch.setattr(learn, "_fit", lambda r, t: trial(r, t, accepted=True))
    learn.run(NOW)
    first = learn.summary(SYMBOL, 1)["latest"]
    report(through="2026-12-22", key="next")
    learn.run(NOW + timedelta(days=2, hours=5))
    next_trial = learn.summary(SYMBOL, 1)
    assert next_trial["latest"]["experiment"] == first["id"]
    assert next_trial["history"][0]["through"] == "2026-12-18"
    report(through="2026-12-28", key="late")
    learn.run(NOW + timedelta(days=8, hours=5))
    assert learn.summary(SYMBOL, 1)["latest"]["experiment"] != first["id"]


def test_restrictions_do_not_disable_live_record_and_settlement(monkeypatch):
    report()
    monkeypatch.setattr(learn, "_fit", trial)
    learn.run(NOW)
    it = s.empty(SYMBOL)
    item = learn.summary(SYMBOL, 1)
    now = NOW.replace(day=21, hour=10)
    state = {"enabled": True, "events": [], "contracts": {SYMBOL: it}}

    def update(stamp, price, side):
        it.update(
            analysis={
                "ready": True,
                "side": side,
                "score": 75,
                "reason": "上涨",
                "levels": [],
                "factors": [{"points": p} for p in (30, 20, 25, 0, 0)],
            },
            quote={
                "price": price,
                "time": s.timestamp(stamp),
                "bid": price - 0.2,
                "ask": price + 0.2,
            },
            bars=[{"time": s.timestamp(stamp), "volume": 10, "close": price}],
            last_poll=s.timestamp(stamp),
        )
        s.evaluate(state, it, stamp, s.market_clock("CFFEX", stamp))
        s.save(state)

    update(now, 2700, "long")
    assert "连续三段" in it["book"]["pending"]["observation"]
    assert not any(e["kind"] == "long" for e in state["events"])
    update(now + timedelta(minutes=5), 2705, "flat")
    forward = learn.summary(SYMBOL, 1)["shadow"]
    assert forward["samples"] == 1 and forward["net"] == 4
    assert learn.policy(item, {"last_close_date": "2026-12-22"})["id"] is None
    assert not learn.summary(SYMBOL, 1, {"last_close_date": "2026-12-22"})["current"]
    assert learn.policy(item, {"last_close_date": "2026-12-21"})["blocked"] == ["long"]


def test_passed_live_filter_suppresses_only_nonmatching_calls():
    it = {
        "_policy": {"id": "test", "active": True, "blocked": [], "rule": "strong75"},
        "analysis": {
            "side": "short",
            "score": -50,
            "factors": [{"points": p} for p in (-30, -20, 0, 0, 0)],
        },
    }
    assert learn.restriction(it, "short")
    it["analysis"]["score"] = -75
    assert not learn.restriction(it, "short")
    it["_policy"].update(id=None, blocked=["short"], active=False)
    assert "等待" in learn.restriction(it, "short")
