"""Isolation, fill timing, tail losses, authority and automatic source review."""

from datetime import timedelta

import httpx
import pytest

from quant import ih_night as ih
from quant import (
    ih_source,
    risk,
    sentinel,
    store,
    swing,
    swing_cost,
    swing_data,
    swing_live,
    twoday,
)
from quant import regime_service as svc
from tests.test_swing import bar, day

FEES = swing_cost.DEFAULT
KEY = "105-5-15-35"
DAYS = ["2026-12-16", "2026-12-17", "2026-12-18"]


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "paper.db")
    store.init()


def test_full_calendar_and_isolation():
    days = ih.dates(DAYS[-1])
    assert len(days) == 1212 and days[0] == "2021-12-20"
    assert days[-243:-241] == ["2025-12-18", "2025-12-19"] and days[-3:] == DAYS
    with pytest.raises(ValueError):
        ih.dates("2026-12-19")
    with pytest.raises(ValueError):
        ih.independent({}, [], [])
    with pytest.raises(ValueError):
        ih.validate(
            {"independentDates": [DAYS[0]]},
            [{"day": DAYS[0]}],
            [{"day": DAYS[0]}, {"day": DAYS[1]}],
        )


@pytest.mark.parametrize(("side", "sign"), [("long", 1), ("short", -1)])
def test_original_uses_close_but_causal_signal_waits_until_next_open(side, sign):
    records = [day(d, "IH2703", 2700) for d in DAYS]
    current = records[1]["bars"]
    current[209].update(close=2700 + 6 * sign, low=2694, high=2706)
    current[224].update(close=2700 - 6 * sign, low=2694, high=2706)
    current[225].update(open=2700 - 5 * sign, low=2695, high=2705)
    current[-1].update(close=2700 - 10 * sign, low=2690, high=2710)
    for r in records[2]["bars"]:
        r.update(open=2700 - 90 * sign, low=2610, high=2790)
    paths = ih.tapes(records, FEES, {s: [KEY] for s in ih.SIDES})
    bench = paths[side]["original15"][0]
    assert bench["entry"] == 2700 - 10 * sign and bench["exitTime"].endswith("10:00:00")
    assert not paths["short" if side == "long" else "long"]["original15"]
    row = paths[side][KEY][0]
    assert row["time"].endswith("14:45:00") and row["entry"] == 2700 - 5 * sign
    assert row["exit"] == 2700 - 90 * sign and row["exitReason"] == "跳空止损"
    assert row["gapGross"] == -80 * 300
    assert (
        sum(row[k] for k in ("beforeGross", "afterGross", "gapGross", "earlyGross"))
        == row["gross"]
    )
    assert row["gap95"] == 0 and row["stress"] < row["net"]
    assert ih.sized(row)["stress"] == pytest.approx(row["stress"] * row["dynamicLots"])
    assert not swing.window([row], DAYS[:2])


def test_gap_budget_cannot_size_away_a_loss():
    p = ih.position(
        {"time": DAYS[1] + " 14:45:00", "atr": 1},
        "long",
        KEY,
        2700,
        "IH2703",
        FEES,
        300,
        0.04,
    )
    assert p["overBudget"] and p["dynamicLots"] == 1 and p["riskPerLot"] > 32000
    with pytest.raises(ValueError, match="交割"):
        ih.position(
            {"time": DAYS[2] + " 14:45:00", "atr": 1},
            "short",
            KEY,
            2700,
            "IH2612",
            FEES,
            300,
            0.01,
        )


def paper(d, points=5):
    p = ih.position(
        {"time": d + " 14:45:00", "atr": 1},
        "long",
        KEY,
        2700,
        "IH2703",
        FEES,
        300,
        0.003,
    )
    row = swing.settle(p, 2700 + points, p["due"], "到期平仓", FEES)
    pressure = swing.settle(
        dict(p), 2700 + points, p["due"], "到期平仓", dict(FEES, slip=2)
    )
    return dict(ih._stress_marks(row, pressure), tracking="ih", missed=False)


def test_remove_complete_exit_days_rebuild_stressed_equity():
    dates = twoday.sessions("CFFEX", DAYS[0], 5)
    rows = [paper(d, x) for d, x in zip(dates, [12, 9, 6, -11, 3], strict=True)]
    rows.insert(1, paper(dates[0], -1))
    stats = ih.stress_metrics(rows)
    assert stats["top3"][0]["stress"] == pytest.approx(
        rows[0]["stress"] + rows[1]["stress"]
    )
    assert stats["exBest3"] == pytest.approx(sum(r["stress"] for r in rows[-2:]))
    assert stats["trimDrawdown"] == pytest.approx(-rows[-2]["stress"])


@pytest.mark.parametrize(
    "fault", ["none", "budget", "missing", "concentrated", "missed", "stale"]
)
def test_live_requires_realistic_same_policy_evidence(fault):
    dates = twoday.sessions("CFFEX", DAYS[0], 30)
    rows = [paper(d) for d in dates]
    if fault == "budget":
        rows[-1]["overBudget"] = True
    if fault == "missing":
        rows[0].pop("stressMarks")
    if fault == "missed":
        rows[0]["missed"] = True
    if fault == "stale":
        rows[0]["tracking"] = "swing"
    if fault == "concentrated":
        rows = [
            paper(d, 40 if i >= 27 else -16 if i < 5 else 3)
            for i, d in enumerate(dates)
        ]
    result = svc.forward(
        rows,
        {"passed": True, "tracking": "ih"},
        True,
        account=risk.book(),
        day=DAYS[1],
        engine=ih,
    )
    assert result["active"] is (fault == "none")


def test_only_later_quotes_may_trigger_and_gap_settles_in_ih_journal(monkeypatch):
    now = svc._parse(DAYS[1] + " 14:45:03")
    clock = svc.market_clock("CFFEX", now)
    item = sentinel.empty("IH0")
    state = {"enabled": True}
    bars = [bar(DAYS[1], i, 2700) for i in range(166, 226)]
    bars[-16].update(close=2705, high=2705)
    item.update(
        audit={"days": [{"day": DAYS[0], "contract": "IH2703"}]},
        bars=bars,
        quote={"time": bars[-1]["time"], "price": 2700, "contract": "IH2703"},
    )
    model = {
        "id": "x",
        "fees": FEES,
        "multiplier": 300,
        "gap95": 0.003,
        **{s: {"rule": KEY, "tracking": s, "sizing": "fixed"} for s in ih.SIDES},
    }

    def context(item, clock, extra, engine):
        assert engine is ih
        return {"current": True, "latest": model, "forward": {"long": {"active": True}}}

    monkeypatch.setattr(svc, "_context", context)
    assert sentinel._observe_swing(state, item, now, clock, "live", True) is None
    assert not item["ih_pending"] and "ih_last" not in item
    item["quote"]["time"] = sentinel.timestamp(now)
    assert sentinel._observe_swing(state, item, now, clock, "live", True)[0] == "long"
    assert not sentinel._observe_swing(state, item, now, clock, "live", True)
    p = item["ih_pending"]["long"]
    p["lastQuote"] = DAYS[1] + " 14:59:58"
    tomorrow = svc._parse(DAYS[2] + " 09:30:02")
    item["quote"].update(
        price=2930, time=sentinel.timestamp(tomorrow), contract="IH2706"
    )
    item["_dated"] = {"IH2703": dict(item["quote"], contract="IH2703", price=2600)}
    swing_live.evaluate(state, item, tomorrow, clock, "warm", True, ih)
    area, _, row = state["_journal"][-1]
    assert area == "ih_live/IH0/long" and row["exit"] == 2600
    assert row["stressMarks"]["worst"] == row["stress"] and row["stress"] < -30000


def test_publication_is_data_only_and_fails_closed(db, monkeypatch):
    now = svc._parse("2026-12-20 18:00:00")
    text = "海通量化团队<b>尾盘涨幅反映</b>示例尾盘涨幅单因子策略表现"
    digest = ih_source.fingerprint(text)
    monkeypatch.setattr(ih_source, "VERSION", digest)
    assert ih_source.status(now)["status"] == "unavailable"

    def fetch(*args, **kwargs):
        return httpx.Response(
            200, content=text.encode(), request=httpx.Request("GET", ih_source.URL)
        )

    monkeypatch.setattr(httpx, "get", fetch)
    assert ih_source.refresh(now)["status"] == "verified"
    text = text.replace("示例", "规则变了")
    assert ih_source.refresh(now + timedelta(hours=23))["status"] == "verified"
    assert ih_source.status(now + timedelta(hours=37))["status"] == "unavailable"
    assert ih_source.refresh(now + timedelta(hours=25))["status"] == "changed"

    def offline(*args, **kwargs):
        raise httpx.ReadTimeout("offline")

    monkeypatch.setattr(httpx, "get", offline)
    assert ih_source.refresh(now + timedelta(hours=27))["status"] == "unavailable"


def test_worker_commits_each_stage_before_reading_next(db, monkeypatch):
    now = svc._parse("2026-12-20 18:00:00")
    report = {"id": "test", "symbol": "IH0", "dates": DAYS[-2:], "through": DAYS[-1]}
    stages = []

    def fake(symbol, dates, now, **kw):
        stages.append(len(dates))
        if len(dates) == 240:
            assert store.recent("ih_frozen", 1)
        if len(dates) == 2:
            assert store.recent("ih_independent", 1) and kw["pair"] == [1]
        return [{"day": d, "contract": "IH2703", "previous": {}} for d in dates]

    monkeypatch.setattr(swing_data, "load", fake)
    monkeypatch.setattr(ih, "walk", lambda *a: {"frozen": True})
    monkeypatch.setattr(ih, "independent", lambda first, *a: dict(first, exam=True))
    monkeypatch.setattr(ih, "validate", lambda second, *a: dict(second, final=True))
    store.write(
        "learning_input", "IH0", {"id": "test", "bars": [1], "digest": svc._digest([1])}
    )
    result = svc.build(report, now, FEES, ih)
    assert (
        stages == [970, 240, 2]
        and result["frozen"]
        and result["exam"]
        and result["final"]
    )
    with pytest.raises(ValueError):
        svc.build(dict(report, symbol="IC0"), now, FEES, ih)


def candidate():
    stats = {
        "samples": 150,
        "stress": 4500,
        "exBest3": 2600,
        "trimDrawdown": 1500,
        "trimDdPct": 1.0,
        "ddPct": 1.0,
        "stressDdPct": 1.1,
        "drawdown": 1600,
        "stressDrawdown": 1700,
    }

    def pair():
        return {"fixed": dict(stats)}

    return {
        "sizing": "fixed",
        "train": pair(),
        "walkForward": dict(stats),
        "roll": pair(),
        "independent": pair(),
        "folds": [{"sizing": "fixed", "stats": pair()} for _ in range(8)],
        "stressPositive": 6,
        "independentFolds": [{"stats": pair()} for _ in range(4)],
    }, {"fixed": dict(stats, samples=1, gaps=1)}


@pytest.mark.parametrize("name", ["train", "roll", "walkForward", "independent"])
@pytest.mark.parametrize(
    ("k", "v"),
    [
        ("stress", 0),
        ("exBest3", 0),
        ("trimDrawdown", 2700),
        ("stressDdPct", 2),
        ("trimDdPct", 2),
        ("stressDrawdown", 4600),
        ("samples", 59),
    ],
)
def test_each_segment_can_veto(name, k, v):
    model, test = candidate()
    assert ih.failures(model, test) == []
    stats = model[name] if name == "walkForward" else model[name]["fixed"]
    stats[k] = v
    assert ih.failures(model, test)


@pytest.mark.parametrize(
    ("k", "v"),
    [
        ("samples", 0),
        ("gaps", 0),
        ("stress", 0),
        ("stressDrawdown", 4800),
        ("stressDdPct", 2),
    ],
)
def test_holdout_separate_veto(k, v):
    model, test = candidate()
    test["fixed"][k] = v
    assert ih.failures(model, test)


def test_future_report_and_reactivation_do_not_revive_live_authority(db, monkeypatch):
    now = svc._parse("2026-12-20 18:00:00")
    report = {
        "symbol": "IH0",
        "id": "pair",
        "through": DAYS[-1],
        "validation": [{}, {}],
    }
    store.write("sentinel_review", "IH0", {"latest": report})
    monkeypatch.setattr(ih_source, "status", lambda now: {"status": "verified"})
    item = sentinel.empty("IH0")
    keys = []
    for slip in [1, 2, 1]:
        fees = dict(FEES, slip=slip)
        key = svc._target(report, fees, ih)
        if not store.get("ih_trials/IH0", key):
            model = {
                "id": key,
                "version": ih.VERSION,
                "sourceVersion": ih_source.VERSION,
                "fees": fees,
                "through": DAYS[-1],
                "gap95": 0.01,
                **{
                    s: {"passed": False, "rule": KEY, "sizing": "fixed"}
                    for s in ih.SIDES
                },
            }
            store.write("ih_trials/IH0", key, model)
        monkeypatch.setattr(svc, "_fees", lambda engine, fee=fees: fee)
        svc._process("IH0", now, fees, ih)
        context = svc._context(item, {"last_close_date": DAYS[-1]}, engine=ih)
        assert context["current"]
        assert not svc._context(item, {"last_close_date": DAYS[1]}, engine=ih)[
            "current"
        ]
        keys.append(context["latest"]["long"]["tracking"])
    assert len(set(keys)) == 3 and not store.recent("ih_qualified/IH0", 1)
