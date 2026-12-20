"""Synthetic fill, qualification and worker fault tests in an isolated DB."""

import json
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from quant import regime, sentinel, store
from quant import regime_service as svc

NOW = datetime.fromisoformat("2026-12-21T10:00:03+08:00")
CLOSED = NOW - timedelta(days=1)
CLOCK = {"last_close_date": "2026-12-18"}
SYMBOL = "IF0"
KEY = next(iter(regime.RULES))


@pytest.fixture(autouse=True)
def paper(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "paper.sqlite")
    store.init()
    store.write("sentinel", "current", {"enabled": True})
    for symbol in ("IF0", "IH0"):
        store.write(
            "sentinel_review",
            symbol,
            {
                "latest": {
                    "id": symbol,
                    "symbol": symbol,
                    "through": "2026-12-18",
                    "validation": [{}, {}],
                },
                "error": "",
            },
        )


def trial(report, now, fees):
    return {
        "id": svc._target(report, fees),
        "fees": fees,
        "version": regime.VERSION,
        "through": report["through"],
        "created": now.isoformat(),
        "long": {"rule": KEY, "passed": True},
        "short": {"rule": KEY, "passed": False},
    }


def history(side="long", n=30, tracking="A"):
    rows = []
    for i in range(n):
        at = NOW - timedelta(days=7 - i // 6, minutes=-5 * (i % 6))
        trade = regime.trade(
            side,
            4000,
            4010 if side == "long" else 3990,
            at.isoformat(" "),
            "假突破反转",
            regime.DEFAULT,
        )
        rows.append({**trade, "tracking": tracking, "missed": False})
    return rows


def test_activation_needs_all_evidence():
    p = {"tracking": "A", "passed": True}
    r = history()
    assert svc.forward(r, p, True)["active"]
    assert not svc.forward(r, p, False)["active"]
    assert not svc.forward(r, {**p, "passed": False}, True)["active"]
    assert not svc.forward(r[:-1], p, True)["active"]
    assert not svc.forward(r + [{**r[0], "missed": True}], p, True)["active"]
    assert not svc.forward(r, {**p, "tracking": "B"}, True)["active"]
    assert not svc.forward([{**x, "time": r[0]["time"]} for x in r], p, True)["active"]
    assert not svc.forward([dict(x, stress=-1) for x in r[:18]] + r[18:], p, True)[
        "active"
    ]
    assert not svc.forward(r[:20] + [dict(x, stress=-1) for x in r[20:]], p, True)[
        "active"
    ]


@pytest.mark.parametrize(
    "settings",
    [
        {},
        {"slip": 0, "open": 0.92, "close": 2.99},
        {"slip": 1, "open": True, "close": 2.99},
        {"slip": 1, "open": 0.92, "close": -1},
    ],
)
def test_bad_pricing_fails_closed(settings, monkeypatch):
    monkeypatch.setattr(svc, "build", trial)
    svc.run(CLOSED)
    (store.DB.parent / "regime-fees.json").write_text(json.dumps(settings))
    ctx = svc._context({"symbol": SYMBOL}, CLOCK)
    assert not ctx["current"] and ctx["error"] and not ctx["forward"]["long"]["active"]


def test_worker_isolation_idempotence_repricing_and_retry(monkeypatch):
    def evaluate(report, now, fees):
        if report["symbol"] == SYMBOL and now < CLOSED + timedelta(minutes=15):
            raise ValueError("离线")
        return trial(report, now, fees)

    worker = Mock(side_effect=evaluate)
    monkeypatch.setattr(svc, "build", worker)
    svc.run(NOW)
    worker.assert_not_called()
    svc.run(CLOSED)
    assert not svc._context({"symbol": "IF0"}, CLOCK)["current"]
    assert svc._context({"symbol": "IH0"}, CLOCK)["current"]
    svc.run(CLOSED + timedelta(seconds=899))
    assert worker.call_count == 2
    svc.run(CLOSED + timedelta(seconds=900))
    ctx = svc._context({"symbol": SYMBOL}, CLOCK)
    assert ctx["current"] and not ctx["error"] and worker.call_count == 3
    svc.run(CLOSED + timedelta(minutes=30))
    assert worker.call_count == 3
    assert len(store.items("regime_qualified/" + SYMBOL)) == 1
    (store.DB.parent / "regime-fees.json").write_text(
        '{"open":1.01,"close":3.01,"slip":2}'
    )
    assert not svc._context({"symbol": SYMBOL}, CLOCK)["current"]
    svc.run(CLOSED + timedelta(minutes=31))
    assert svc._context({"symbol": SYMBOL}, CLOCK)["current"]
    assert len(store.items(svc._area(SYMBOL))) == 2


def _prepare(monkeypatch):
    monkeypatch.setattr(svc, "build", trial)
    svc.run(CLOSED)
    item = sentinel.empty(SYMBOL)
    item.update(
        quote={
            "price": 4000,
            "time": sentinel.timestamp(NOW),
            "bid": 3999.8,
            "ask": 4000.2,
        },
        last_poll=sentinel.timestamp(NOW),
        bars=[{"time": "2026-12-21 10:00:00", "close": 4000, "volume": 100}],
        analysis={
            "ready": True,
            "side": "flat",
            "reason": "neutral",
            "levels": [],
            "score": 0,
        },
    )
    monkeypatch.setattr(
        svc,
        "_features",
        lambda bars: {"sign": 1, "eff": 0.1, "delta": 0, "turn": 0.5, "wick": 2.0},
    )
    return item


def _qualify(item, side="long"):
    policy = svc._context(item, CLOCK)["latest"][side]
    store.write_many(
        [
            (svc._journal(SYMBOL, side), r["time"], r)
            for r in history(side, tracking=policy["tracking"])
        ]
    )


def test_old_regime_can_be_scored_but_never_authorize_an_alert(monkeypatch):
    item = _prepare(monkeypatch)
    _qualify(item)
    state = {"enabled": True, "events": []}
    clock = {**CLOCK, "state": "open"}
    sentinel.evaluate(state, item, NOW, clock)
    sentinel.evaluate(state, item, NOW, clock)
    assert not state["events"]
    assert svc.summary(item, CLOCK, "live")["signal"] == "long"
    assert svc.summary(item, CLOCK, "risk")["signal"] == "flat"
    assert item["regime_pending"]["kind"] == "假突破反转"
    end = NOW + timedelta(minutes=5)
    item["quote"].update(time=sentinel.timestamp(end), price=3600)
    svc.evaluate(state, item, end, clock, "ending", True)
    row = state["_journal"][0][2]
    assert row["net"] < -400 and not row["missed"]
    assert not svc._context(item, CLOCK, state["_journal"])["forward"]["long"]["active"]
    assert "regime_pending" not in item


def test_unqualified_simulates_but_does_not_emit_or_backfill(monkeypatch):
    item = _prepare(monkeypatch)
    state = {}
    assert not svc.evaluate(state, item, NOW, CLOCK, "live", True)
    assert item["regime_pending"] and not item["regime_pending"]["promoted"]
    assert svc.summary(item, CLOCK, "live")["signal"] == "flat"
    svc.evaluate(state, item, NOW + timedelta(seconds=331), CLOCK, "risk", False)
    assert state["_journal"][0][2]["missed"] and "net" not in state["_journal"][0][2]


@pytest.mark.parametrize(
    "block",
    ["stale", "wrong_source", "offline", "revised", "risk", "late", "off", "short"],
)
def test_alert_never_bypasses_gate(block, monkeypatch):
    item = _prepare(monkeypatch)
    _qualify(item)
    clock = CLOCK.copy()
    mode = "live"
    now = NOW
    if block == "stale":
        clock["last_close_date"] = "2026-12-22"
    if block == "wrong_source":
        item["audit"] = {"error": "价格冲突"}
    if block == "revised":
        store.write("sentinel_review", SYMBOL, {"latest": {"id": "new"}})
    if block == "offline":
        store.write("sentinel_review", SYMBOL, {"error": "无法核验"})
    if block in ("risk", "off"):
        mode = block
    if block == "late":
        now += timedelta(seconds=28)
    if block == "short":
        _qualify(item, "short")
        monkeypatch.setattr(
            svc,
            "_features",
            lambda bars: {"sign": -1, "eff": 0.1, "delta": 0, "turn": 0.5, "wick": 2.0},
        )
    assert not svc.evaluate({}, item, now, clock, mode, True)
    assert not item.get("regime_pending", {}).get("promoted")
