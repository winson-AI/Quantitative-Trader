"""Offline CFFEX daily-record and two-session minute reconciliation tests."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from quant import cffex, reconcile

DATES = ["2026-12-17", "2026-12-18"]
NOW = datetime.fromisoformat("2026-12-18T15:00:30+08:00")
ALIAS = "IH0"
OLD, NEW = "IH2612", "IH2703"

# CFFEX's XML mixes cash-settlement fields, closing prices and non-index rows.
ROW = """<dailydata>
  <tradingday>20261218</tradingday><instrumentid>IH2703  </instrumentid>
  <openprice>2711.6000</openprice><highestprice>2727.2000</highestprice>
  <lowestprice>2708.0000</lowestprice><volume>23791</volume>
  <openinterest>55724.0000</openinterest><closeprice>2726.4000</closeprice>
  <settlementprice>2719.4000</settlementprice><presettlementprice>2707.6000</presettlementprice>
  <productid>IH</productid></dailydata>"""
XML = f"""<dailydatas>{ROW}
  <dailydata><instrumentid>HO2703-C-2700</instrumentid></dailydata>
  <dailydata><instrumentid>T2703</instrumentid></dailydata>
  <dailydata><instrumentid>小计</instrumentid></dailydata>
</dailydatas>""".encode()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("unmocked network request")

    monkeypatch.setattr(httpx, "get", unexpected)
    monkeypatch.setattr(reconcile.alternate_futures, "connect", unexpected)


def test_exchange_fields_and_daily_url_ignore_settlement_and_non_index_rows(
    monkeypatch,
):
    url = "http://www.cffex.com.cn/sj/hqsj/rtj/202612/18/index.xml"
    response = httpx.Response(200, content=XML, request=httpx.Request("GET", url))
    get = Mock(return_value=response)
    monkeypatch.setattr(httpx, "get", get)
    data = cffex.official(DATES[1])
    assert get.call_args.args[0] == url
    assert data == {
        NEW: {
            "contract": NEW,
            "provider": "中金所",
            "date": DATES[1],
            "open": 2711.6,
            "high": 2727.2,
            "low": 2708,
            "price": 2726.4,
            "volume": 23791,
            "oi": 55724,
        }
    }


@pytest.mark.parametrize(
    "bad",
    [
        XML.replace(b"20261218", b"20261217"),
        XML.replace(b"productid>IH", b"productid>IC"),
        XML.replace(b"IH2703", b"IH2713"),
        XML.replace(b"closeprice", b"no_close"),
        XML.replace(b"2726.4000", b"2728.0"),
        XML.replace(b"55724.0000", b"55724.5"),
        XML.replace(b"23791", b"-1"),
        XML.replace(b"2708.0000", b"nan"),
        XML.replace(ROW.encode(), ROW.encode() * 2),
        b"<!DOCTYPE dailydatas>" + XML,
        XML[:-20],
    ],
)
def test_invalid_ambiguous_or_incomplete_exchange_file_is_rejected(bad):
    with pytest.raises(ValueError):
        cffex.parse(bad, DATES[1])


def test_exchange_marks_expiry_only_on_reported_delivery_date():
    def parse(expiry):
        xml = XML.replace(b"IH2703", b"IH2612").replace(
            b"</productid>", f"</productid><expiredate>{expiry}</expiredate>".encode()
        )
        return cffex.parse(xml, DATES[1])[OLD]

    assert parse("20261218")["expiry"] == DATES[1]
    assert "expiry" not in parse("20261221")


def test_sina_daily_contract_identity_and_duplicate_day(monkeypatch):
    data = {
        "d": DATES[1],
        "o": 2711.6,
        "h": 2727.2,
        "l": 2708,
        "c": 2726.4,
        "s": 2719.4,
        "v": 23791,
        "p": 55724,
    }
    response = Mock()
    response.json.return_value = [data]
    monkeypatch.setattr(cffex, "_get", lambda url: response)
    assert cffex.sina_daily(ALIAS, DATES)[DATES[1]]["contract"] is None
    row = cffex.sina_daily(NEW, DATES)[DATES[1]]
    assert row["contract"] == NEW and row["price"] == 2726.4 and row["oi"] == 55724
    response.json.return_value = [data, data]
    with pytest.raises(ValueError):
        cffex.sina_daily(NEW, DATES)


def test_continuous_match_requires_unique_day_identity_excluding_disputed_price():
    day = DATES[1]
    records = cffex.parse(XML, day)
    row = records[NEW]
    hint = dict(row, contract=None, price=2727)
    assert cffex.match(ALIAS, records, day, hint, None, None) == row
    for change in (
        {"volume": 23790},
        {"oi": 55725},
        {"date": DATES[0]},
        {"contract": OLD},
    ):
        assert not cffex.match(ALIAS, records, day, hint | change, None, None)
    assert not cffex.match(ALIAS, records, day, None, None, None)
    for stamp in ("2026-12-18 14:59:59", "2026-12-17 15:00:00"):
        assert not cffex.match(ALIAS, records, day, None, None, row | {"time": stamp})
    assert (
        cffex.match(ALIAS, records, day, None, None, row | {"time": day + " 15:00:08"})
        == row
    )
    records[OLD] = dict(row, contract=OLD)
    assert not cffex.match(ALIAS, records, day, hint, None, None)
    assert cffex.match(NEW, records, day, None, None, None) == row


def minutes(record):
    """Construct 240 independent close-labelled rows with the requested OHLCV and OI."""
    bars = []
    for clock in ("09:30", "13:00"):
        opening = datetime.fromisoformat(record["date"] + " " + clock)
        for offset in range(1, 121):
            price = record["open"]
            bars.append(
                {
                    "time": (opening + timedelta(minutes=offset)).isoformat(" "),
                    "open": price,
                    "high": price,
                    "low": price,
                    "close": price,
                    "volume": record["volume"] // 240,
                    "oi": record["oi"],
                }
            )
    bars[-1].update(high=record["high"], low=record["low"], close=record["price"])
    bars[-1]["volume"] += record["volume"] % 240
    return bars


@pytest.fixture
def feeds(monkeypatch):
    # Synthetic rollover. Both expiries are available on each day.
    second = cffex.parse(XML, DATES[1])[NEW]
    first = dict(
        second, contract=OLD, date=DATES[0], price=2708.8, volume=30000, oi=61570
    )
    records = {
        DATES[0]: {OLD: first, NEW: dict(first, contract=NEW, volume=40000)},
        DATES[1]: {NEW: second, OLD: dict(second, contract=OLD, volume=40000)},
    }
    series = {
        r["date"]: dict(r, provider="新浪", contract=None) for r in (first, second)
    }
    snap = dict(
        series[DATES[1]],
        symbol=ALIAS,
        time=DATES[1] + " 15:00:00",
        bid=2726.4,
        ask=2727,
    )
    state = SimpleNamespace(
        records=records,
        series=series,
        primary=minutes(first) + minutes(second),
        quotes={ALIAS: snap},
        tq={},
        east={},
        vendor={},
        books={},
    )
    providers = [
        (reconcile.alternate_futures, "fetch_history", lambda *args, **kwargs: []),
        (cffex, "official", lambda day: state.records[day]),
        (cffex, "sina_daily", lambda symbol, days: state.series),
        (reconcile.vendor_futures, "fetch_closes", lambda symbols: state.vendor),
        (reconcile.eastmoney_futures, "fetch_universe", lambda: state.books),
        (
            reconcile.alternate_futures,
            "fetch_bundle",
            lambda codes, now, **kwargs: {
                c: state.tq[c] for c in codes if c in state.tq
            },
        ),
        (
            reconcile.eastmoney_futures,
            "fetch_minutes",
            lambda code, now: state.east.get(code, []),
        ),
    ]
    for module, name, handler in providers:
        mock = Mock(side_effect=handler)
        monkeypatch.setattr(module, name, mock)
        setattr(state, name, mock)
    return state


def check(feeds, *, dates=DATES, now=NOW, bindings=None):
    return reconcile.check({ALIAS: feeds.primary}, feeds.quotes, dates, now, bindings)[
        ALIAS
    ]


@pytest.mark.parametrize("now", [NOW, NOW.astimezone(UTC)])
def test_rollover_verified_per_day_with_primary_minutes(feeds, now):
    original = deepcopy(feeds.primary)
    result = check(feeds, now=now)
    assert (
        not result["error"]
        and result["bars"] == original
        and len(result["bars"]) == 480
    )
    assert [d["contract"] for d in result["days"]] == [OLD, NEW]
    for entry in result["days"]:
        assert set(entry["sources"]) == {"中金所", "新浪"}
        assert entry["selected"] == "新浪" and not entry["replaced"]
    assert result["quote"]["contract"] == NEW
    assert feeds.primary == original
    assert feeds.official.call_count == 2
    feeds.fetch_closes.assert_called_once()
    feeds.fetch_minutes.assert_not_called()


@pytest.mark.parametrize("field,bad", [("close", 2727), ("volume", 10), ("oi", 10)])
def test_conflict_replaces_whole_day_without_mutating_primary(feeds, field, bad):
    replacement = deepcopy(feeds.primary[240:])
    replacement[10]["oi"] += 1  # Detect replacing only the disputed final value.
    feeds.tq[NEW] = replacement
    feeds.primary[-1][field] = bad
    feeds.quotes[ALIAS]["price"] = 2727
    feeds.vendor[ALIAS] = dict(
        feeds.records[DATES[1]][NEW], time=DATES[1] + " 15:00:08"
    )
    result = check(feeds)
    assert not result["error"] and result["bars"] == feeds.primary[:240] + replacement
    assert result["quote"] is None  # Reject the contradictory bid/ask snapshot.
    first, second = result["days"]
    assert first["selected"] == "新浪" and second["selected"] == "天勤"
    assert second["replaced"] and second["minutes"] == 240
    assert {"天勤", "中金所", "九期网"} <= set(second["sources"])
    assert second["close"] == 2726.4 and feeds.primary[-1][field] == bad
    if field == "volume":
        assert second["raw"]["volume"] == sum(b["volume"] for b in feeds.primary[240:])
    else:
        assert second["raw"]["price" if field == "close" else field] == bad


def test_missing_minute_and_tq_outage_switch_to_eastmoney_month(feeds):
    original = deepcopy(feeds.primary)
    feeds.primary.pop(300)
    feeds.fetch_bundle.side_effect = TimeoutError()
    feeds.east[NEW] = original[240:]
    result = check(feeds)
    assert not result["error"] and result["bars"] == original
    assert result["days"][1]["selected"] == "东方财富"
    assert {call.args[0] for call in feeds.fetch_minutes.call_args_list} == {NEW}


def test_incomplete_alternatives_cannot_be_stitched_together(feeds):
    feeds.tq[NEW] = feeds.primary[241:]
    feeds.east[NEW] = feeds.primary[240:-1]
    feeds.primary.pop(300)
    result = check(feeds)
    assert result["error"] and not result.get("bars")


def test_close_anchored_rescue_uses_one_month_and_one_provider(feeds):
    original = deepcopy(feeds.primary)
    feeds.primary.pop(300)
    feeds.fetch_bundle.side_effect = TimeoutError()
    feeds.fetch_history.side_effect = lambda code, now, n, through: original[240:]
    result = check(feeds)
    assert not result["error"] and result["bars"] == original
    feeds.fetch_history.assert_called_once_with(NEW, NOW, 240, through=DATES[1])
    assert result["days"][1]["sources"].count("天勤") == 1
    feeds.fetch_history.side_effect = lambda code, now, n, through: original[:240]
    assert check(feeds)["error"]


def test_dated_month_can_use_exchange_and_tq_during_sina_outage(feeds):
    feeds.sina_daily.side_effect = TimeoutError()
    feeds.fetch_universe.side_effect = TimeoutError()
    feeds.fetch_closes.side_effect = TimeoutError()
    feeds.tq[NEW] = minutes(feeds.records[DATES[0]][NEW]) + feeds.primary[240:]
    result = reconcile.check({NEW: []}, {}, DATES, NOW)[NEW]
    assert not result["error"] and len(result["bars"]) == 480
    for day in result["days"]:
        assert day["contract"] == NEW and day["selected"] == "天勤"
        assert set(day["sources"]) == {"中金所", "天勤"}


def test_ambiguous_main_does_not_discard_a_verified_dated_month(feeds):
    feeds.records[DATES[0]][NEW]["volume"] = feeds.series[DATES[0]]["volume"]
    result = reconcile.check(
        {ALIAS: feeds.primary, NEW: feeds.primary}, feeds.quotes, DATES, NOW
    )
    assert result[ALIAS]["error"] and not result[NEW]["error"]
    assert len(result[NEW]["bars"]) == 480


def test_exchange_outage_requires_second_provider_not_another_sina_endpoint(feeds):
    feeds.official.side_effect = TimeoutError()
    bindings = {ALIAS: dict(zip(DATES, (OLD, NEW), strict=True))}
    assert check(feeds, bindings=bindings)["error"]
    feeds.east = {OLD: feeds.primary[:240], NEW: feeds.primary[240:]}
    result = check(feeds, bindings=bindings)
    assert not result["error"] and len(result["bars"]) == 480
    assert all(set(d["sources"]) == {"新浪", "东方财富"} for d in result["days"])
    # A fresh successful call never licenses a prior day contract on a different day.
    assert check(feeds, bindings={ALIAS: {DATES[1]: NEW}})["error"]


def test_missing_official_file_can_resolve_unique_dated_quotation(feeds):
    feeds.records[DATES[1]] = {}
    feeds.books[NEW] = dict(
        feeds.quotes[ALIAS], symbol=NEW, contract=NEW, provider="东方财富"
    )
    result = check(feeds)
    assert not result["error"] and result["days"][1]["contract"] == NEW
    feeds.books[OLD] = dict(feeds.books[NEW], symbol=OLD, contract=OLD)
    assert check(feeds)["error"]


def test_mismatched_binding_or_absent_all_sources_never_succeeds(feeds):
    feeds.official.side_effect = TimeoutError()
    feeds.tq = {"IF2703": feeds.primary, NEW: feeds.primary}
    bad = {ALIAS: {DATES[0]: "IF2703", DATES[1]: NEW}}
    assert check(feeds, bindings=bad)["error"]
    feeds.sina_daily.side_effect = TimeoutError()
    feeds.fetch_bundle.side_effect = TimeoutError()
    feeds.fetch_minutes.side_effect = TimeoutError()
    assert check(feeds)["error"]


@pytest.mark.parametrize(
    "dates",
    [[], DATES[:1], DATES[::-1], [DATES[0], DATES[0]], [DATES[0], "2026-12-21"]],
)
def test_invalid_date_window_never_hits_providers(feeds, dates):
    assert check(feeds, dates=dates)["error"]
    feeds.official.assert_not_called()


def test_automated_conflict_retry_and_redo_preserves_experience(
    feeds, monkeypatch, tmp_path
):
    from quant import sentinel as s
    from quant import store

    monkeypatch.setattr(store, "DB", tmp_path / "test.sqlite3")
    store.init()
    now = [NOW + timedelta(hours=5)]
    monkeypatch.setattr(s, "now_local", lambda: now[0])
    monkeypatch.setattr(
        s.futures_feed, "fetch_quotes", lambda syms: deepcopy(feeds.quotes)
    )
    monkeypatch.setattr(
        s.futures_feed, "fetch_minutes", lambda symbol, stamp: deepcopy(feeds.primary)
    )
    state = s.read()
    item = state["contracts"][ALIAS]
    state["contracts"] = {ALIAS: item}
    item.update(cost=1.5, levels=[{"name": "测试", "direction": "up", "price": 2729.0}])
    store.write("sentinel", "current", state)
    store.write("experience/IH0/trend", "x", {"params": {"stop_loss": 5}})
    genuine = deepcopy(feeds.primary[240:])
    feeds.primary[-1]["close"] = 2727
    s.tick(startup=True)

    def row():
        return s.status()["contracts"][0]

    assert row()["review"]["error"] and not row()["review"]["latest"]
    assert not row()["book"]["samples"]
    before = feeds.official.call_count
    now[0] += timedelta(minutes=14)
    s.tick()
    assert feeds.official.call_count == before
    feeds.tq[NEW] = genuine
    now[0] += timedelta(minutes=1)
    s.tick()
    repaired = row()
    report = repaired["review"]["latest"]
    assert not repaired["issue"] and not repaired["review"]["error"]
    assert report["minutes"] == 480 and report["cost"] == 1.5
    assert report["validation"][-1]["selected"] == "天勤"
    assert report["validation"][-1]["raw"]["price"] == 2727
    assert (
        repaired["minute_source"] == "天勤" and repaired["bars"][-1]["close"] == 2726.4
    )
    assert not repaired["book"]["samples"] and repaired["levels"] == item["levels"]
    assert store.get("experience/IH0/trend", "x") == {"params": {"stop_loss": 5}}
    # Reload and recheck without duplicating the report. Then break the
    # alternative and verify that the last certified series survives.
    s.tick(startup=True)
    assert row()["review"]["latest"] == report and not row()["review"]["history"]
    feeds.tq.clear()
    s.tick(startup=True)
    assert row()["review"]["latest"] == report and row()["review"]["error"]
    assert row()["bars"][-1]["close"] == 2726.4
