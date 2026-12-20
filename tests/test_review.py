"""Two-session reviews use fresh closes without ever adopting a rule."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from quant import desk, review, store, tuning
from quant.catalog import INDICES, resolve
from quant.strategies import STRATEGIES, WARMUP, normalize_params
from quant.twoday import sessions
from tests.test_desk import CN, FUTURE, US, history
from tests.test_tuning import SAMPLE

FIRST = datetime.fromisoformat("2026-12-18T22:00Z")
PAIR = ["2026-12-17", "2026-12-18"]
NEXT = ["2026-12-21", "2026-12-22"]
EXPERIENCE = "单笔亏损达到５％就止损，最长持有1天"


def fresh(asset, *, through, count=200):
    data = history(asset, through=through, count=count)
    days = sessions(asset["market"], through, count)
    for bar, day in zip(data["bars"], days, strict=True):
        bar["date"] = day
    return data


@pytest.fixture
def env(monkeypatch, tmp_path):
    state = SimpleNamespace(now=FIRST, fetch=Mock(side_effect=fresh))
    monkeypatch.setattr(store, "DB", tmp_path / "review.sqlite3")
    monkeypatch.setattr(store, "STARTERS", [US])
    monkeypatch.setattr(desk, "now_utc", lambda: state.now)
    monkeypatch.setattr(desk, "fetch_bars", state.fetch)
    store.init()
    return state


def schedule(env, stamp=None):
    if stamp:
        env.now = datetime.fromisoformat(stamp)
    review.schedule(env.now)


def status(asset=US, strategy="trend"):
    return review.context(asset["symbol"], strategy)


def adopt(asset=US, *, base=None, **changes):
    symbol = asset["symbol"]
    draft = tuning.Submission(symbol=symbol, strategy="trend", base_id=base, **changes)
    run = tuning.validate(draft)
    tuning.apply(symbol, "trend", tuning.Adoption(id=run["id"], base_id=base))
    return run


def test_initial_watchlist_covers_every_strategy_once_and_survives_restart(env):
    assets = [US, CN, FUTURE, resolve("110022", "fund"), resolve("510300.SS", "etf")]
    for asset in assets[1:]:
        store.write("watch", asset["symbol"], asset)
    schedule(env)
    assert env.fetch.call_count == len(assets)
    assert {call.args[0]["symbol"] for call in env.fetch.call_args_list} == {
        a["symbol"] for a in assets
    }
    ids = set()
    for asset in assets:
        for strategy in STRATEGIES:
            ctx = status(asset, strategy)
            report = ctx["latest"]
            assert ctx["history"] == [report]
            assert not ctx["error"] and not ctx["due"]
            assert ctx["next_date"] == "2026-12-22"
            assert report["version"] is None and report["dates"] == PAIR
            assert report["params"] == report["original"] == normalize_params(strategy)
            assert report["before"]["return_pct"] == report["after"]["return_pct"]
            assert report["delta_pct"] == 0
            ids.add(report["id"])
    assert len(ids) == len(assets) * len(STRATEGIES)
    assert not store.items("rules")
    store.init()
    env.fetch.reset_mock()
    schedule(env)
    schedule(env, "2026-12-20T22:00Z")
    schedule(env, "2026-12-21T22:00Z")
    env.fetch.assert_not_called()
    assert len(status()["history"]) == 1


def test_only_an_index_with_an_active_rule_joins_routine_reviews(env):
    index = INDICES[0]
    choice = adopt(index, params={"fast_days": 9})
    schedule(env)
    env.fetch.reset_mock()
    schedule(env, "2026-12-22T22:00Z")
    assert {call.args[0]["symbol"] for call in env.fetch.call_args_list} == {
        US["symbol"],
        index["symbol"],
    }
    report = status(index)["latest"]
    assert report["version"] == choice["id"] and report["dates"] == NEXT
    assert not status(index, "reversion")["history"]


def test_due_is_exchange_local_and_skips_weekends_and_christmas(env):
    store.write("watch", CN["symbol"], CN)
    schedule(env, "2026-12-23T22:00Z")
    assert status(US)["next_date"] == "2026-12-28"
    assert status(CN)["next_date"] == "2026-12-25"
    env.fetch.reset_mock()
    schedule(env, "2026-12-24T18:10Z")  # NYSE early close, just one new session.
    env.fetch.assert_not_called()
    schedule(env, "2026-12-25T22:00Z")
    env.fetch.assert_called_once_with(CN, through="2026-12-25")
    assert status(CN)["latest"]["dates"] == ["2026-12-24", "2026-12-25"]
    env.fetch.reset_mock()
    schedule(env, "2026-12-27T22:00Z")
    schedule(env, "2026-12-28T20:59:59Z")
    env.fetch.assert_not_called()
    env.now = datetime.fromisoformat("2026-12-28T21:01Z")
    assert status()["due"]
    schedule(env)
    env.fetch.assert_called_once_with(US, through="2026-12-28")
    assert status()["latest"]["dates"] == ["2026-12-24", "2026-12-28"]


def test_missed_cycles_catch_up_only_latest_pair(env):
    schedule(env)
    first = status()["latest"]
    env.fetch.reset_mock()
    schedule(env, "2026-12-30T22:00Z")
    schedule(env)
    env.fetch.assert_called_once_with(US, through="2026-12-30")
    latest, previous = status()["history"]
    assert previous == first
    assert latest["dates"] == ["2026-12-29", "2026-12-30"]
    assert status()["next_date"] == "2027-01-04"


def test_adopted_experience_fee_and_baseline_survive_scheduled_review(env):
    choice = adopt(experience=EXPERIENCE, ticks=SAMPLE, fee=27.5)
    initial = status()["latest"]
    assert initial["version"] == choice["id"] and initial["dates"] == PAIR
    assert status()["next_date"] == NEXT[-1]
    rules = store.items("rules")
    schedule(env)
    assert status()["latest"] == initial
    env.fetch.reset_mock()
    schedule(env, "2026-12-22T22:00Z")
    env.fetch.assert_called_once_with(US, through=NEXT[-1])
    report = status()["latest"]
    assert report["version"] == choice["id"] and report["dates"] == NEXT
    assert report["fee"] == 27.5
    assert report["params"] == choice["params"]
    assert report["original"] == choice["original"]
    assert report["params"]["stop_loss"] == 5
    assert report["params"]["take_profit"] == 1.3
    assert report["params"]["max_hold"] == 1
    # The original trend carries a position over both closes. The one-day
    # limit already exited the revised position before this measured pair.
    assert report["before"]["return_pct"] == pytest.approx(100 * (300 / 298 - 1))
    assert report["after"]["return_pct"] == 0
    delta = report["after"]["return_pct"] - report["before"]["return_pct"]
    assert delta != 0 and report["delta_pct"] == pytest.approx(delta)
    assert store.items("rules") == rules
    assert tuning.context("AAPL", "trend")["history"] == [choice]
    with store.connect() as db:
        payload = "\n".join(row[0] for row in db.execute("SELECT value FROM records"))
    assert "101.278" not in payload and "单笔亏损达到５％就止损" not in payload


def test_replacing_rule_changes_review_version_not_its_original_baseline(env):
    first = adopt(params={"fast_days": 8}, fee=7)
    second = adopt(base=first["id"], params={"stop_loss": 3}, fee=13)
    latest = status()["latest"]
    assert latest["version"] == second["id"]
    assert latest["original"] == first["params"]
    assert latest["fee"] == 13
    schedule(env, "2026-12-22T22:00Z")
    assert status()["latest"]["version"] == second["id"]
    assert status()["latest"]["original"] == first["params"]
    tuning.apply("AAPL", "trend", tuning.Adoption(id=None, base_id=second["id"]))
    schedule(env)
    reset = status()["latest"]
    assert reset["version"] is None and reset["params"] == normalize_params("trend")
    store.init()
    ctx = tuning.context("AAPL", "trend")
    assert not ctx["base_id"]
    assert [e["id"] for e in ctx["library"]] == [second["id"], first["id"]]
    assert ctx["library"][0]["parent"] == first["id"]


def test_corrected_experience_keeps_tick_summary_and_isolates_old_version_error(env):
    first = adopt(experience=EXPERIENCE, ticks=SAMPLE, fee=9)
    env.fetch.side_effect = TimeoutError()
    with pytest.raises(HTTPException):
        review.refresh("AAPL", "trend")
    assert status()["error"]
    env.fetch.side_effect = fresh
    corrected = tuning.validate(
        tuning.Submission(
            symbol="AAPL",
            strategy="trend",
            base_id=first["id"],
            correction_id=first["id"],
            params={"stop_loss": 3},
            fee=9,
        )
    )
    assert corrected["params"] == first["params"] | {"stop_loss": 3}
    assert corrected["tick_summary"] == first["tick_summary"]
    assert status()["version"] == first["id"]
    assert len(tuning.context("AAPL", "trend")["library"]) == 1
    tuning.apply(
        "AAPL", "trend", tuning.Adoption(base_id=first["id"], id=corrected["id"])
    )
    assert not status()["error"]
    assert status()["version"] == corrected["id"] and len(status()["history"]) == 1
    schedule(env, "2026-12-22T22:00Z")
    store.init()
    latest = status()["latest"]
    saved, original = tuning.context("AAPL", "trend")["library"]
    assert latest["params"] == saved["params"] == corrected["params"]
    assert latest["original"] == original["params"] == first["params"]
    assert saved["parent"] == original["id"] and saved["tick_days"] == 1


def test_manual_comparison_uses_adopted_cost_and_deduplicates_unchanged_input(env):
    # Only two tradable bars after warmup. Both buy at 299, and only the
    # one-day rule sells at 300, so the extra fee is directly observable.
    env.fetch.side_effect = lambda asset, through: fresh(
        asset, through=through, count=WARMUP + 2
    )
    adopt(params={"max_hold": 1}, fee=100)
    env.now = datetime.fromisoformat("2026-12-22T22:00Z")
    report = review.refresh("AAPL", "trend")["latest"]
    assert report["dates"] == NEXT and report["fee"] == 100
    assert report["before"]["return_pct"] == pytest.approx(
        100 * (300 / (299 * 1.01) - 1)
    )
    assert report["after"]["return_pct"] == pytest.approx(
        100 * (300 * 0.99 / (299 * 1.01) - 1)
    )
    again = review.refresh("AAPL", "trend")
    assert again["latest"] == report and len(again["history"]) == 2


def test_in_flight_change_cannot_attach_old_comparison_to_reset_rule(env):
    first = adopt(params={"max_hold": 3})

    def change_while_fetching(asset, *, through):
        tuning.apply("AAPL", "trend", tuning.Adoption(id=None, base_id=first["id"]))
        return fresh(asset, through=through)

    env.fetch.side_effect = change_while_fetching
    with pytest.raises(HTTPException) as error:
        review.refresh("AAPL", "trend")
    assert error.value.status_code == 409
    assert status()["version"] is None and not status()["history"]


def test_exchange_close_during_download_preserves_last_known_good_result(env):
    schedule(env)
    prior = status()["latest"]
    env.now = datetime.fromisoformat("2026-12-22T20:59:59Z")

    def cross_close(asset, *, through):
        env.now += timedelta(seconds=2)
        return fresh(asset, through=through)

    env.fetch.side_effect = cross_close
    with pytest.raises(HTTPException) as error:
        review.refresh("AAPL", "trend")
    assert error.value.status_code == 503
    assert status()["latest"] == prior and status()["error"]
    env.fetch.side_effect = fresh
    schedule(env)  # Retry immediately since the expected closing date changed.
    assert status()["latest"]["dates"] == NEXT and not status()["error"]


@pytest.mark.parametrize("issue", ["offline", "conflict", "stale", "short", "gap"])
def test_manual_refresh_rejects_bad_data_even_with_valid_cache(env, issue):
    choice = adopt(params={"fast_days": 8}, fee=17)
    saved = status()["latest"]
    env.fetch.reset_mock()
    if issue == "offline":
        env.fetch.side_effect = TimeoutError()
    else:
        data = fresh(US, through=PAIR[0] if issue == "stale" else PAIR[1])
        if issue == "conflict":
            data.update(verified=False, verification="同日价格不符")
        if issue == "short":
            data["bars"] = data["bars"][-(WARMUP + 1) :]
        if issue == "gap":
            data["bars"].pop(-2)
        env.fetch.side_effect = None
        env.fetch.return_value = data
    with pytest.raises(HTTPException) as error:
        review.refresh("AAPL", "trend")
    assert error.value.status_code == 503
    env.fetch.assert_called_once_with(US, through=PAIR[-1])
    assert status()["latest"] == saved and status()["error"]
    assert tuning.context("AAPL", "trend")["base_id"] == choice["id"]
    env.fetch.reset_mock()
    env.fetch.side_effect = fresh
    result = review.refresh("AAPL", "trend")
    env.fetch.assert_called_once_with(US, through=PAIR[-1])
    assert not result["error"] and result["latest"]["fee"] == 17


def test_outage_isolated_and_retried_after_15_minutes(env):
    store.write("watch", CN["symbol"], CN)
    schedule(env)
    initial = status()["latest"]

    def outage(asset, *, through):
        if asset == US:
            raise TimeoutError()
        return fresh(asset, through=through)

    env.fetch.side_effect = outage
    schedule(env, "2026-12-22T22:00Z")
    assert status()["latest"] == initial and status()["error"]
    assert status(CN)["latest"]["dates"] == NEXT and not status(CN)["error"]
    env.fetch.reset_mock()
    env.fetch.side_effect = fresh
    env.now += timedelta(minutes=14, seconds=59)
    schedule(env)
    env.fetch.assert_not_called()
    env.now += timedelta(seconds=1)
    schedule(env)
    env.fetch.assert_called_once_with(US, through=NEXT[-1])
    assert not status()["error"] and status()["latest"]["dates"] == NEXT
    assert status()["history"][1] == initial
