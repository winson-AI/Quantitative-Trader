"""CFFEX integration tests with a local clock, synthetic feed and isolated SQLite."""

from datetime import datetime, timedelta
from unittest.mock import Mock

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from quant import sentinel as s
from quant import store


def at(clock):
    return datetime.fromisoformat(f"2026-12-21T{clock}+08:00")


def contract(symbol="IF0"):
    return next(c for c in s.status()["contracts"] if c["symbol"] == symbol)


def events(*kinds):
    return [
        e for e in s.status()["events"] if e["symbol"] == "IF0" and e["kind"] in kinds
    ]


def command(op, **kwargs):
    return s.update(s.Command(op=op, **kwargs))


class Tape:
    now = at("10:00:03")
    price = 4000
    slope = 1
    delay = 0
    spread = 0.4
    no_bid = False
    no_quotes = False
    no_minutes = False
    minute_lag = 0
    volume = 100
    close_offset = 0

    def quotes(self, symbols):
        if self.no_quotes:
            raise ValueError("offline")
        stamp = self.now - timedelta(seconds=self.delay)
        return {
            symbol: {
                "symbol": symbol,
                "time": s.timestamp(stamp),
                "price": self.price,
                "bid": 0 if self.no_bid else self.price - self.spread / 2,
                "ask": self.price + self.spread / 2,
            }
            for symbol in symbols
        }

    def minutes(self, symbol, now):
        if self.no_minutes:
            raise ValueError("minute outage")
        end = now.replace(second=0) - timedelta(minutes=self.minute_lag)
        if end < at("09:31"):
            end = at("15:00") - timedelta(days=3)
        elif at("11:30") <= end < at("13:01"):
            end = at("11:30")
        else:
            end = min(end, at("15:00"))
        opening = (
            end.replace(hour=9, minute=30)
            if end.hour < 12
            else end.replace(hour=13, minute=0)
        )
        count = min(25, (end - opening) // timedelta(minutes=1))
        bars = []
        for i in reversed(range(count)):
            close = self.price + self.close_offset - i * self.slope
            bars.append(
                {
                    "time": s.timestamp(end - timedelta(minutes=i)),
                    "open": close,
                    "high": close + 0.2,
                    "low": close - 0.2,
                    "close": close,
                    "volume": self.volume,
                    "oi": 1000,
                }
            )
        return bars

    def tick(self, seconds=0, *, clock=None, startup=False):
        self.now = at(clock) if clock else self.now + timedelta(seconds=seconds)
        s.tick(startup=startup)
        return contract()


@pytest.fixture
def tape(tmp_path, monkeypatch):
    stub = Tape()
    monkeypatch.setattr(store, "DB", tmp_path / "sentinel.sqlite3")
    store.init()
    monkeypatch.setattr(s, "now_local", lambda: stub.now)
    monkeypatch.setattr(s, "notify_local", Mock())
    monkeypatch.setattr(s.futures_feed, "fetch_quotes", Mock(side_effect=stub.quotes))
    monkeypatch.setattr(s.futures_feed, "fetch_minutes", Mock(side_effect=stub.minutes))
    # Single-feed scheduler fixtures exercise the original risk gates. Source
    # selection with independent provider responses is tested separately.
    monkeypatch.setattr(
        s.feed_router, "route", lambda items, quotes, now, fresh: quotes
    )

    def review_fixture(state, fresh, quotes, checks, start):
        state["_reviews"] = {
            symbol: (fresh[symbol], manual) for symbol, manual in checks.items()
        }
        for symbol in checks:
            state["contracts"][symbol]["retry_review"] = start.timestamp() + 900

    monkeypatch.setattr(s, "_verify", review_fixture)
    return stub


def test_scheduler_idle_open_pause_resume_and_lunch(tape):
    batch = s.futures_feed.fetch_quotes
    assert tape.tick(clock="08:00", startup=True)["mode"] == "idle"
    tape.tick(60)
    assert batch.call_count == 1
    assert tape.tick(clock="09:31:03")["mode"] == "warm"
    assert tape.tick(clock="10:00:03")["mode"] == "live"
    minutes = s.futures_feed.fetch_minutes.call_count
    tape.tick(10)
    assert s.futures_feed.fetch_minutes.call_count == minutes
    assert batch.call_count == 4
    command("disable")
    assert tape.tick(10)["mode"] == "off"
    assert batch.call_count == 4
    command("enable")
    assert contract()["mode"] == "live"
    assert tape.tick(clock="11:31")["mode"] == "idle"
    count = batch.call_count
    tape.tick(clock="12:00")
    assert batch.call_count == count
    assert tape.tick(clock="13:00:03")["mode"] == "warm"
    assert tape.tick(clock="13:20:03")["mode"] == "live"


def test_both_directions_independent_cooldowns_and_no_crossing_a_gap(tape):
    command("pin", symbol="IF0", price=4001)
    command("pin", symbol="IF0", price=4002, direction="up")

    def hits():
        return [e["kind"] for e in events("up", "down") if "自设" in e["text"]]

    tape.tick()
    for seconds, price in [(10, 4003), (10, 4000), (10, 4003), (10, 4000)]:
        tape.price = price
        tape.tick(seconds)
    assert hits() == ["down", "up", "up"]
    tape.tick(30)
    tape.price = 4003
    tape.tick(30)
    assert hits() == ["up", "up", "down", "up", "up"]
    tape.price = 4000
    tape.tick(36)
    assert len(hits()) == 5
    # Wait out the upward cooldown. A failed scan alone invalidates the anchor.
    tape.tick(30)
    tape.tick(10)
    tape.no_quotes = True
    tape.tick(10)
    tape.no_quotes = False
    tape.price = 4003
    tape.tick(10)
    assert len(hits()) == 5


def test_automatic_thresholds_use_previous_sample(tape):
    tape.tick(clock="10:00:53")
    tape.price = 3998
    tape.tick(10)
    # The newly computed high is below 3998, the prior high was 3999.2.
    assert any("3999.2" in e["text"] for e in events("down"))


def test_changes_in_side_and_cost_do_not_rewrite_open_prediction(tape):
    row = tape.tick()
    pending = row["book"]["pending"]
    assert row["side"] is None
    assert row["control_side"] == pending["side"] == "long"
    tape.slope = -1
    tape.price = 4004
    tape.now += timedelta(seconds=60)
    command("cost", symbol="IF0", cost=2)
    assert contract()["side"] is None
    assert contract()["control_side"] == "short"
    assert contract()["book"]["pending"] == pending
    # Changing a paper control must not originate live direction alerts.
    assert not events("long", "short")
    book = tape.tick(240)["book"]
    assert book["long"] == {"samples": 1, "wins": 1, "net": 3}
    assert book["pending"]["side"] == "short" and book["pending"]["cost"] == 2
    tape.slope, tape.price = 0, 3999
    book = tape.tick(300)["book"]
    assert book["short"] == {"samples": 1, "wins": 1, "net": 3}
    assert book["net"] == 6 and not book["pending"]


@pytest.mark.parametrize("opening", ["11:25:00", "14:55:00"])
def test_final_quote_only_settles_and_stops_polling(tape, opening):
    assert tape.tick(clock=opening)["book"]["pending"]
    assert tape.tick(10)["mode"] == "ending"
    tape.no_quotes = True
    assert tape.tick(293)["book"]["pending"]
    tape.no_quotes, tape.price, tape.delay = False, 4005, 13
    row = tape.tick(10)
    assert row["mode"] == "idle" and row["side"] is None
    assert row["book"]["net"] == 4 and not row["book"]["pending"]
    last = s.futures_feed.fetch_quotes.call_count
    tape.tick(10)
    assert s.futures_feed.fetch_quotes.call_count == last


@pytest.mark.parametrize(
    "changes",
    [
        {"delay": -1},
        {"delay": 26},
        {"delay": 4},
        {"no_quotes": True},
        {"spread": 2.2},
        {"no_bid": True},
        {"no_minutes": True},
        {"minute_lag": 2},
        {"volume": 0},
        {"delay": 3, "close_offset": 1},
    ],
)
def test_risk_gate_blocks_fresh_direction_and_new_forecasts(tape, changes):
    vars(tape).update(changes)
    row = tape.tick()
    assert row["mode"] == "risk" and row["side"] is None
    assert row["book"]["pending"] is None
    assert events("risk") and not events("long", "short")


def test_quote_staleness_rollback_and_missed_outcomes(tape):
    first = tape.tick()
    tape.delay = 11
    row = tape.tick(10)
    assert row["mode"] == "risk" and row["quote"] == first["quote"]
    tape.delay = 0
    assert tape.tick(10)["mode"] == "live"
    tape.now += timedelta(seconds=26)
    assert (
        contract()["mode"] == "risk"
    )  # Read must recheck freshness if a worker stalls.
    tape.no_quotes = True
    assert tape.tick(285)["book"]["missed"] == 1
    book = tape.tick(10)["book"]
    assert book["missed"] == 1 and not book["samples"] and not book["pending"]


def test_wide_spread_suppresses_new_calls_but_scores_valid_last_trade(tape):
    tape.tick()
    tape.spread, tape.price = 3.0, 4005
    row = tape.tick(300)
    assert row["mode"] == "risk" and row["side"] is None
    assert row["book"]["net"] == 4 and not row["book"]["pending"]


def test_late_receipt_cannot_fill_a_missed_forecast_with_a_recent_price(tape):
    first = tape.tick()
    assert first["book"]["pending"]["due"] == "2026-12-21 10:05:03"
    # Receive at 10:05:43. The print at 10:05:23 is fresh but arrived too late.
    tape.price, tape.delay = 4005, 20
    row = tape.tick(340)
    assert row["mode"] == "live"
    assert row["book"]["missed"] == 1 and row["book"]["samples"] == 0
    assert not row["book"]["recent"]


def test_pause_expires_pending_without_network_or_replaying_old_price(tape):
    assert tape.tick()["book"]["pending"]
    command("disable")
    book = tape.tick(331)["book"]
    assert book["missed"] == 1 and not book["samples"] and not book["pending"]
    assert s.futures_feed.fetch_quotes.call_count == 1
    command("enable")
    assert contract()["book"]["pending"]["time"] == s.timestamp(tape.now)


def test_drift_gate_continues_scoring_until_recovery(tape):
    tape.tick()
    for _ in range(9):
        assert tape.tick(300)["mode"] == "live"
    row = tape.tick(300)
    assert row["mode"] == "observe" and row["side"] is None
    assert row["book"]["samples"] == 10 and row["book"]["pending"]["side"] == "long"
    tape.price += 20
    row = tape.tick(300)
    assert row["mode"] == "live" and row["control_side"] == "long"
    assert row["book"]["samples"] == 11 and row["book"]["net"] > 0


def test_drift_gate_treats_decimal_break_even_as_nonpositive(tape):
    tape.tick()
    # 10 index points gained, 10 paid. Last three nets are -0.6, +0.4 and +0.2.
    for price in [4001, 4002, 4003, 4004, 4005, 4006, 4007, 4007.4, 4008.8, 4010]:
        tape.price = price
        row = tape.tick(300)
    assert row["book"]["samples"] == 10 and row["book"]["net"] == 0
    assert row["mode"] == "observe" and row["side"] is None


def test_replay_gate_is_direction_specific(tape, monkeypatch):
    replay = {"long": {"samples": 20, "net": 0}, "short": {"samples": 20, "net": 1}}
    monkeypatch.setattr(s.intraday, "replay", lambda bars, cost: replay)
    row = tape.tick()
    assert row["mode"] == "observe" and row["side"] is None
    assert row["book"]["pending"]["side"] == "long"
    assert not events("long")
    tape.slope = -1
    assert tape.tick(60)["control_side"] == "short"
    assert not events("short")


def test_settings_are_persistent_and_archived_by_month(tape):
    tape.slope = 0
    symbol = "IF2701"
    command("add", symbol=symbol)
    command("pin", symbol=symbol, price=4012, direction="down")
    command("cost", symbol=symbol, cost=1.5)
    before = contract(symbol)
    command("remove", symbol=symbol)
    assert symbol not in s.read()["contracts"]
    store.init()
    command("add", symbol=symbol)
    after = contract(symbol)
    assert after["levels"] == before["levels"] and after["cost"] == 1.5
    command("unpin", symbol=symbol, price=4012, direction="down")
    assert not contract(symbol)["levels"]
    tape.no_minutes = True
    with pytest.raises(HTTPException) as failure:
        command("cost", symbol=symbol, cost=0.5)
    assert failure.value.status_code == 422 and contract(symbol)["cost"] == 1.5


def test_local_notifications_are_opt_in_and_failures_do_not_drop_events(
    tape, monkeypatch
):
    monkeypatch.setattr(s.platform, "system", lambda: "Darwin")
    tape.tick()
    s.notify_local.assert_not_called()
    assert command("notifications", notify=True)["notify"]
    s.notify_local.assert_called_once()
    tape.tick(10)
    s.notify_local.assert_called_once()
    s.notify_local.side_effect = OSError()
    command("pin", symbol="IF0", price=3997, direction="down")
    tape.price = 3996
    tape.tick(10)
    assert s.status()["notice_error"] and events("down")
    assert not command("notifications", notify=False)["notify"]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_sentinel_api_uses_saved_settings_and_rejects_invalid_prices(tape):
    from quant.app import app

    # ASGITransport drives only the routes, without launching background workers.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        path = "/api/sentinel"
        pin = {"op": "pin", "symbol": "IF0", "price": 4001}
        assert (await client.post(path, json=pin)).status_code == 200
        assert (await client.post(path, json=pin | {"price": -1})).status_code == 422
        rows = (await client.get(path)).json()["contracts"]
        row = next(r for r in rows if r["symbol"] == "IF0")
        assert [level["price"] for level in row["levels"]] == [4001]
        assert "anchor" not in row and "cooldown" not in row


def test_rejected_commands_leave_state_unchanged(tape):
    command("add", symbol="IF2701")
    command("pin", symbol="IF0", price=4090)
    initial = s.read()
    for args in [
        {"op": "remove", "symbol": "IF0"},
        {"op": "remove", "symbol": "IF2701"},  # pending evaluation
        {"op": "add", "symbol": "IF2611"},
        {"op": "add", "symbol": "IF2701"},
        {"op": "pin", "symbol": "IF0", "price": 4090},
        {"op": "cost", "symbol": "IC2705", "cost": 3},
    ]:
        with pytest.raises(HTTPException):
            command(**args)
        assert s.read() == initial


@pytest.mark.parametrize(
    "args",
    [
        {"op": "trade"},
        {"op": "add", "symbol": "IF2713"},
        {"op": "pin", "symbol": "IF0", "price": -1},
        {"op": "pin", "symbol": "IF0", "price": float("nan")},
        {"op": "pin", "symbol": "IF0", "price": 4000, "direction": "bad"},
        {"op": "cost", "symbol": "IF0", "cost": True},
        {"op": "disable", "overwrite": True},
    ],
)
def test_command_schema_rejects_bad_inputs(args):
    with pytest.raises(ValidationError):
        s.Command(**args)


def test_forecast_journal_preserves_facts_and_misses(tape):
    import csv
    import io

    def csv_rows():
        result = s.export("IF0").body.decode("utf-8-sig")
        return list(csv.DictReader(io.StringIO(result)))

    assert csv_rows() == []
    first = tape.tick()
    issued = csv_rows()[0]
    assert issued["状态"] == "待复核" and issued["得分"] == str(
        first["analysis"]["score"]
    )
    tape.price += 6
    tape.slope = -1
    tape.tick(300)
    settled, second = csv_rows()
    assert settled["状态"] == "已复核" and float(settled["净点数"]) == 5
    assert (
        settled["快照时间"] == issued["快照时间"] and settled["得分"] == issued["得分"]
    )
    assert second["方向"] == "偏空" and second["状态"] == "待复核"
    command("disable")
    tape.tick(340)
    _, missed = csv_rows()
    assert missed["状态"] == "漏评" and not missed["净点数"] and not missed["到期价"]


def test_journal_marks_observation_and_does_not_mix_symbols(tape, monkeypatch):
    replay = {"long": {"samples": 24, "net": -1}, "short": {"samples": 1, "net": 5}}
    monkeypatch.setattr(s.intraday, "replay", lambda bars, cost: replay)
    tape.tick()
    tape.tick(10)
    rows = store.items("sentinel_calls/IF0")
    assert len(rows) == 1
    assert "回放" in next(iter(rows.values()))["observation"]
    with pytest.raises(HTTPException):
        s.export("IF2703")


def test_pin_is_immediately_armed_without_blinding_other_levels(tape):
    tape.tick()
    command("pin", symbol="IF0", price=4001)
    command("pin", symbol="IF0", price=4002)
    tape.price = 4003
    tape.tick(10)
    assert len([e for e in events("up") if "自设" in e["text"]]) == 2


def test_anomaly_alert_has_separate_cooldown(tape, monkeypatch):
    original = s.intraday.analyze
    monkeypatch.setattr(
        s.intraday,
        "analyze",
        lambda bars: original(bars) | {"alerts": [{"key": "volume", "text": "放量"}]},
    )
    tape.tick()
    tape.tick(10)
    assert len(events("anomaly")) == 1
    tape.tick(290)
    assert len(events("anomaly")) == 2


def test_two_day_review_retains_known_conflict_after_quote_rolls():
    stamp = "2026-12-18 15:00:00"
    item = {
        "minute_problem": "",
        "problem": "",
        "quote": {"time": "2026-12-21 10:00:00"},
        "closes": {stamp: 2726.4},
    }
    bars = [{"time": stamp, "close": 2727.0}]
    assert "同刻价格不一致" in s._review_error(item, bars, at("10:00"))
    assert not s._review_error(item, [{"time": stamp, "close": 2726.4}], at("10:00"))
    item["quote"]["time"] = "2026-12-22 15:00:00"
    assert not s._review_error(item, bars, at("16:00") + timedelta(days=1))


def test_retries_transient_minute_failure_after_hours(tape):
    tape.no_minutes = True
    tape.tick(clock="21:00", startup=True)
    assert contract()["review"]["error"]
    count = s.futures_feed.fetch_minutes.call_count
    tape.tick(898)
    assert s.futures_feed.fetch_minutes.call_count == count
    tape.no_minutes = False
    tape.tick(3)
    assert s.futures_feed.fetch_minutes.call_count > count
    assert not contract()["minute_problem"]
