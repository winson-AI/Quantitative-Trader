"""Regression comparisons use fresh data and may only be adopted explicitly."""

from datetime import datetime
from unittest.mock import Mock

import httpx
import pytest

from quant import app, desk, store
from tests.test_desk import CN, US, history

BASE = "/api/tuning"
RULE = BASE + "/AAPL/trend"
DRAFT = {"symbol": "AAPL", "strategy": "trend"}
RUN = BASE + "/validate"
NOW = datetime.fromisoformat("2026-12-20T00:00:00+08:00")
CLOSE = "2026-12-18"
SAMPLE = """timestamp,price,volume,symbol
2026-12-10 09:30:02,100,100,AAPL
2026-12-10 10:15:02,101.278,200,AAPL
2026-12-10 15:59:32,98,100,AAPL"""


@pytest.fixture
def anyio_backend():
    return "asyncio"


pytestmark = pytest.mark.anyio


@pytest.fixture
async def env(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB", tmp_path / "tune.sqlite3")
    monkeypatch.setattr(store, "STARTERS", [US, CN])
    monkeypatch.setattr(desk, "now_utc", lambda: NOW)
    mock = Mock(side_effect=history)
    monkeypatch.setattr(desk, "fetch_bars", mock)
    store.init()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app.app), base_url="http://testserver"
    ) as client:
        yield client, mock


async def test_personal_experience_works_end_to_end(env):
    client, mock = env
    body = DRAFT | {
        "experience": "短均线10日，长均线60日，止损5%，最多持有10天",
        "fee": 21,
    }
    draft = (
        await client.post(
            BASE + "/preview", json=DRAFT | {"experience": body["experience"]}
        )
    ).json()
    assert draft["params"]["stop_loss"] == 5
    mock.assert_not_called()
    run = (await client.post(RUN, json=body)).json()
    mock.assert_called_once_with(US, through=CLOSE)
    assert run["params"]["max_hold"] == 10 and run["original"]["max_hold"] == 0
    assert run["fee"] == 21
    assert len(run["equity"]) == 61 and run["equity"][-1]["date"] == CLOSE
    assert run["before"]["full"]["return_pct"] != run["after"]["full"]["return_pct"]
    baseline = (await client.get("/api/detail/AAPL?fee=21")).json()
    assert (
        baseline["analyses"]["trend"]["backtest"]["return_pct"]
        == run["before"]["full"]["return_pct"]
    )
    assert not baseline["rules"]
    assert not (await client.get(RULE)).json()["base_id"]
    payload = {"id": run["id"], "base_id": None}
    assert (
        await client.post(BASE + "/600519.SS/trend/apply", json=payload)
    ).status_code == 404
    assert (await client.post(RULE + "/apply", json=payload)).status_code == 200
    tuned = (await client.get("/api/detail/AAPL?fee=21")).json()
    assert (
        tuned["analyses"]["trend"]["backtest"]["return_pct"]
        == run["after"]["full"]["return_pct"]
    )
    assert tuned["analyses"]["breakout"] == baseline["analyses"]["breakout"]
    assert tuned["analyses"]["trend"]["indicators"]["ewma10"] > 0
    snapshot = desk.make_report("US", NOW, "preopen")
    store.write("reports", "2026-12-21/US", snapshot)
    assert snapshot["entries"][0]["rules"]["trend"]["id"] == run["id"]
    assert (await client.post(RUN, json=body)).status_code == 409
    assert (await client.post(RULE + "/apply", json=payload)).status_code == 409
    assert (
        await client.post(RULE + "/apply", json={"base_id": run["id"], "id": None})
    ).status_code == 200
    assert (await client.get("/api/detail/AAPL?fee=21")).json() == baseline
    assert (await client.get("/api/reports")).json()["history"][0] == snapshot


async def test_tick_calibration_replay_and_privacy(env):
    client, mock = env
    run = (await client.post(RUN, json=DRAFT | {"ticks": SAMPLE})).json()
    assert run["params"]["stop_loss"] == 2 and run["params"]["take_profit"] == 1.3
    assert run["recent_days"] == run["later_days"] == 6
    assert run["equity"][1]["date"] == "2026-12-11"
    assert "101.278" not in (await client.get(RULE)).text
    store.init()
    stored = (await client.get(RULE)).json()["history"]
    assert stored == [run]
    another = (await client.post(RUN, json=DRAFT | {"prior_id": run["id"]})).json()
    assert another["params"] == run["params"]
    assert another["tick_summary"] == run["tick_summary"]
    assert another["id"] != run["id"]
    assert mock.call_count == 2


async def test_no_unseen_samples_is_distinguished(env):
    client, _ = env
    run = (
        await client.post(RUN, json=DRAFT | {"ticks": SAMPLE.replace("12-10", "12-18")})
    ).json()
    assert run["later_days"] == 0 and run["recent_days"] == 60


@pytest.mark.parametrize("mode", ["offline", "stale", "conflict", "short"])
async def test_failed_fresh_refresh_cannot_use_cached_prices(env, mode):
    client, mock = env
    draft = DRAFT | {"params": {"fast_days": 11}}
    good = (await client.post(RUN, json=draft)).json()
    if mode == "offline":
        mock.side_effect = TimeoutError()
    else:
        mock.side_effect = None
        data = history(
            US,
            through="2026-12-17" if mode == "stale" else CLOSE,
            count=80 if mode == "short" else 200,
        )
        if mode == "conflict":
            data["verified"] = False
        mock.return_value = data
    assert (await client.post(RUN, json=draft)).status_code == 503
    assert (
        await client.post(RULE + "/apply", json={"base_id": None, "id": good["id"]})
    ).status_code == 409
    assert len((await client.get(RULE)).json()["history"]) == 1
    assert mock.call_count == 2


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"params": {"fast_days": False}},
        {"experience": "止损5%，不要止损"},
        {"params": {"code": "arbitrary"}},
        {"ticks": SAMPLE.replace("AAPL", "MSFT")},
        {"experience": "SECRET" * 501},
        {"fee": -12},
    ],
)
async def test_invalid_inputs_not_saved_or_echoed(env, body):
    client, mock = env
    response = await client.post(RUN, json=DRAFT | body)
    assert response.status_code == 422
    assert "SECRET" not in response.text
    assert not (await client.get(RULE)).json()["history"]
    mock.assert_not_called()


async def test_revisions_require_rerun(env):
    client, _ = env
    run = (await client.post(RUN, json=DRAFT | {"params": {"fast_days": 10}})).json()
    prices = store.get("prices", "AAPL")
    prices["bars"][0]["volume"] += 1
    store.write("prices", "AAPL", prices)
    assert (
        await client.post(RULE + "/apply", json={"base_id": None, "id": run["id"]})
    ).status_code == 409
    assert not store.get("rules", "AAPL")
