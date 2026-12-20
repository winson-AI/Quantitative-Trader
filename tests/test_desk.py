"""Exercise the scheduler, persistence, signals and API without external data."""

from datetime import UTC, date, datetime, timedelta
from unittest.mock import Mock

import httpx
import pytest

from quant import app, desk, store
from quant.catalog import INDICES, resolve

CN = resolve("600519.SS", "stock")
US = resolve("AAPL", "stock")
FUTURE = resolve("IF0", "future")
T5 = datetime.fromisoformat("2026-12-21T01:25Z")


def history(asset, *, through, count=200):
    """Synthetic, ascending prices ending on the specified close date."""
    day = date.fromisoformat(through)
    bars = []
    while len(bars) < count:
        if day.weekday() < 5:
            price = 300.0 - len(bars)
            bars.append(
                {
                    "date": day.isoformat(),
                    "open": price,
                    "high": price + 1,
                    "low": price - 1,
                    "close": price,
                    "volume": 1000,
                }
            )
        day -= timedelta(days=1)
    return {
        "bars": bars[::-1],
        "source": "fixture",
        "verified": True,
        "verification": "已校验",
    }


@pytest.fixture
def fetch(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "test.sqlite3")
    monkeypatch.setattr(store, "STARTERS", [])
    monkeypatch.setattr(desk, "INDICES", [])
    monkeypatch.setattr(app, "INDICES", [])
    stub = Mock(side_effect=history)
    monkeypatch.setattr(desk, "fetch_bars", stub)
    store.init()
    return stub


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client(anyio_backend):
    # ASGITransport lets the tests drive the scheduler clock themselves.
    transport = httpx.ASGITransport(app=app.app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as http:
        yield http


def tick(monkeypatch, now, startup=False):
    monkeypatch.setattr(desk, "now_utc", lambda: now.astimezone(UTC))
    desk.schedule(now, startup=startup)


def assert_blocked(entry):
    assert entry["issue"]
    assert not entry["analyses"]
    assert entry["model"] is None


@pytest.mark.parametrize(
    "asset,instant,through",
    [
        (CN, "2026-12-21T01:25Z", "2026-12-18"),
        (FUTURE, "2026-12-21T01:25Z", "2026-12-18"),
        (US, "2026-12-21T14:25Z", "2026-12-18"),
        (US, "2026-07-06T13:25Z", "2026-07-02"),  # DST, observed July 4 holiday
    ],
)
def test_preopen_rechecks_cache_once_and_excludes_current_bar(
    fetch, monkeypatch, asset, instant, through
):
    store.write("watch", asset["symbol"], asset)
    now = datetime.fromisoformat(instant)
    tick(monkeypatch, now - timedelta(seconds=1), startup=True)
    assert not store.items("reports")
    fetch.assert_called_once_with(asset, through=through)
    fetch.reset_mock()

    # Even if a provider leaks a partial candle it must not reach the model.
    data = history(asset, through=through)
    data["bars"].append(history(asset, through=instant[:10], count=1)["bars"][0])
    fetch.side_effect = None
    fetch.return_value = data
    tick(monkeypatch, now)
    market = asset["market"]
    day = instant[:10]
    report = store.get("reports", f"{day}/{market}")
    assert report["market"] == market and report["session"] == day
    assert report["mode"] == "preopen" and report["through"] == through
    (entry,) = report["entries"]
    assert entry["symbol"] == asset["symbol"] and not entry["issue"]
    assert entry["date"] == entry["model"]["test_end"] == through
    assert entry["count"] == 200
    assert entry["analyses"].keys() == desk.STRATEGIES.keys()
    for analysis in entry["analyses"].values():
        assert analysis["backtest"]["end"] == through
        assert "equity" not in analysis["backtest"]
    assert "bars" not in entry
    assert store.get("prices", asset["symbol"])["bars"][-1]["date"] == through

    tick(monkeypatch, now + timedelta(seconds=5))
    store.init()  # Simulate a service restart during the same session.
    tick(monkeypatch, now + timedelta(minutes=15), startup=True)
    fetch.assert_called_once_with(asset, through=through)
    assert store.items("reports") == {f"{day}/{market}": report}


def test_catchup_uses_local_session_day_and_separate_market_reports(fetch, monkeypatch):
    for asset in (CN, FUTURE, US):
        store.write("watch", asset["symbol"], asset)
    tick(monkeypatch, datetime.fromisoformat("2026-12-21T12:00+08:00"), startup=True)
    assert set(store.items("reports")) == {"2026-12-21/CN", "2026-12-21/CFFEX"}
    # After midnight in Shanghai, still the prior trading day in New York.
    tick(monkeypatch, datetime.fromisoformat("2026-12-22T01:00+08:00"))
    reports = store.items("reports")
    assert len(reports) == 3
    for asset in (CN, FUTURE, US):
        report = reports[f"2026-12-21/{asset['market']}"]
        assert report["mode"] == "catchup"
        assert report["through"] == "2026-12-18"
        assert [row["symbol"] for row in report["entries"]] == [asset["symbol"]]


@pytest.mark.parametrize("cause", ["offline", "conflict", "regression"])
def test_failed_verification_keeps_cache_blocks_signals_and_retries(
    fetch, monkeypatch, cause
):
    symbol = CN["symbol"]
    store.write("watch", symbol, CN)
    tick(monkeypatch, T5 - timedelta(minutes=1))
    cached = store.get("prices", symbol)
    if cause == "offline":
        fetch.side_effect = TimeoutError()
    elif cause == "conflict":
        fetch.side_effect = None
        fetch.return_value = dict(
            history(CN, through="2026-12-18"),
            verified=False,
            verification="同日价格不符",
        )
    else:
        fetch.side_effect = None
        fetch.return_value = history(CN, through="2026-12-17")
    tick(monkeypatch, T5)
    assert store.get("prices", symbol) == cached
    assert_blocked(desk.detail(CN, T5))
    assert_blocked(store.get("reports", "2026-12-21/CN")["entries"][0])

    fetch.reset_mock()
    fetch.side_effect = history
    tick(monkeypatch, T5 + timedelta(seconds=5))
    fetch.assert_not_called()
    tick(monkeypatch, T5 + timedelta(minutes=2))
    fetch.assert_called_once_with(CN, through="2026-12-18")
    assert not store.get("errors", symbol)
    assert desk.detail(CN, T5)["analyses"]
    assert store.get("reports", "2026-12-21/CN")["entries"][0]["analyses"]


def test_preopen_retries_only_lagging_assets_and_preserves_verified_entries(
    fetch, monkeypatch
):
    fund = resolve("110022", "fund")
    short = resolve("510300.SS", "etf")
    for asset in (CN, fund, short):
        store.write("watch", asset["symbol"], asset)

    def partial(asset, *, through):
        if asset == fund:
            return history(asset, through="2026-12-17")
        return history(
            asset, through=through, count=desk.WARMUP if asset == short else 200
        )

    fetch.side_effect = partial
    tick(monkeypatch, T5)
    before = store.get("reports", "2026-12-21/CN")
    healthy, lagging, too_short = before["entries"]
    assert not healthy["issue"]
    assert_blocked(lagging)
    assert_blocked(too_short)

    # A separate manual cache change must not affect a successful archived entry.
    store.write("errors", CN["symbol"], "临时错误")
    fetch.side_effect = history
    fetch.reset_mock()
    tick(monkeypatch, T5 + timedelta(seconds=90))
    tick(monkeypatch, T5 + timedelta(seconds=180))
    fetch.assert_called_once_with(fund, through="2026-12-18")
    after = store.get("reports", "2026-12-21/CN")
    assert after["mode"] == "preopen" and after["created"] == before["created"]
    assert after["entries"][0] == healthy
    assert after["entries"][1]["analyses"]
    assert after["entries"][2] == too_short


@pytest.mark.parametrize("delay", [0, 10])
def test_after_open_only_live_cache_is_repaired(fetch, monkeypatch, delay):
    # Include the case where the service missed T-5 and archived a catch-up.
    now = T5 + timedelta(minutes=delay)
    store.write("watch", CN["symbol"], CN)
    fetch.side_effect = TimeoutError()
    tick(monkeypatch, now)
    saved = store.get("reports", "2026-12-21/CN")
    assert saved["mode"] == ("preopen" if delay == 0 else "catchup")
    assert_blocked(saved["entries"][0])
    fetch.side_effect = history
    fetch.reset_mock()
    tick(monkeypatch, now + timedelta(minutes=5))
    fetch.assert_not_called()
    later = now + timedelta(minutes=16)
    tick(monkeypatch, later)
    fetch.assert_called_once_with(CN, through="2026-12-18")
    assert desk.detail(CN, later)["analyses"]
    assert store.get("reports", "2026-12-21/CN") == saved


def test_retry_finishing_after_open_cannot_rewrite_preopen_history(fetch, monkeypatch):
    store.write("watch", CN["symbol"], CN)
    fetch.side_effect = TimeoutError()
    tick(monkeypatch, T5)
    saved = store.items("reports")
    fetch.side_effect = history
    opened = T5 + timedelta(minutes=5)
    monkeypatch.setattr(desk, "now_utc", lambda: opened)
    desk.schedule(opened - timedelta(seconds=5))
    assert desk.detail(CN, opened)["analyses"]
    assert store.items("reports") == saved


def test_first_report_completed_late_is_labelled_catchup(fetch, monkeypatch):
    store.write("watch", CN["symbol"], CN)
    opened = T5 + timedelta(minutes=5)
    monkeypatch.setattr(desk, "now_utc", lambda: opened)
    desk.schedule(opened - timedelta(seconds=5))
    report = store.get("reports", "2026-12-21/CN")
    assert report["mode"] == "catchup"
    assert report["created"] == opened.isoformat()
    assert report["through"] == "2026-12-18"


def test_empty_watchlist_updates_indices_without_archiving_or_polling(
    fetch, monkeypatch
):
    monkeypatch.setattr(desk, "INDICES", INDICES)
    store.write("watch", FUTURE["symbol"], FUTURE)
    store.delete("watch", FUTURE["symbol"])
    tick(monkeypatch, T5)
    assert set(store.items("prices")) == {a["symbol"] for a in INDICES}
    assert not store.items("reports")
    fetch.reset_mock()
    tick(monkeypatch, T5 + timedelta(seconds=5))
    tick(monkeypatch, T5 + timedelta(minutes=10), startup=True)
    fetch.assert_not_called()
    tick(monkeypatch, datetime.fromisoformat("2026-12-21T14:25Z"))
    assert not store.items("reports")
    assert not store.get("attempt", "CFFEX")


@pytest.mark.parametrize(
    "last,count", [("2026-12-17", 200), ("2026-12-18", desk.WARMUP)]
)
@pytest.mark.anyio
async def test_stale_or_short_history_blocks_api_signals(
    fetch, monkeypatch, last, count, client
):
    store.write("watch", CN["symbol"], CN)
    fetch.side_effect = None
    fetch.return_value = history(CN, through=last, count=count)
    tick(monkeypatch, T5)
    quote = (await client.get("/api/dashboard")).json()["watch"][0]
    assert quote["issue"] and quote["expected"] == "2026-12-18"
    assert_blocked((await client.get(f"/api/detail/{CN['symbol']}")).json())
    reports = (await client.get("/api/reports")).json()
    assert_blocked(reports["history"][0]["entries"][0])
    preview = next(r for r in reports["preview"] if r["market"] == "CN")
    assert_blocked(preview["entries"][0])


@pytest.mark.anyio
async def test_manual_refresh_does_not_rewrite_archived_preopen_report(
    fetch, monkeypatch, client
):
    store.write("watch", CN["symbol"], CN)
    tick(monkeypatch, T5)
    saved = store.items("reports")
    assert saved["2026-12-21/CN"]["entries"][0]["analyses"]
    fetch.side_effect = TimeoutError()
    with desk.sync_lock:
        assert (await client.post("/api/refresh")).status_code == 409
    assert (await client.post("/api/refresh")).json()["watch"][0]["issue"]
    assert_blocked((await client.get(f"/api/detail/{CN['symbol']}")).json())
    assert (await client.get("/api/reports")).json()["history"] == list(saved.values())
    assert store.items("reports") == saved
