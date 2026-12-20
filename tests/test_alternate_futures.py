"""Offline DIFF frames. No network, account, credentials or application state."""

import json
from contextlib import nullcontext
from datetime import datetime
from unittest.mock import Mock

import pytest

from quant import alternate_futures as tq

NOW = datetime.fromisoformat("2026-12-18T07:00:00Z")
CODE = "CFFEX.IH2703"
QUOTE = {
    "instrument_id": CODE,
    "datetime": "2026-12-18 14:59:59.999500",
    "open": 2711.6,
    "highest": 2727.2,
    "lowest": 2708,
    "last_price": 2726.4,
    "volume": 23791,
    "open_interest": 55724,
    "pre_close": 2708.8,
    "upper_limit": 2978.2,
    "lower_limit": 2437,
    "bid_price1": 2726.4,
    "bid_volume1": 3,
    "ask_price1": 2727,
    "ask_volume1": 2,
}
BAR = {
    "datetime": 1797577140000000000,
    "open": 2726.8,
    "high": 2727.2,
    "low": 2725.3999,
    "close": 2726.3999,
    "close_oi": 55724,
    "volume": 326,
}


def _feed(monkeypatch, *updates):
    ws = Mock()
    frames = [json.dumps({"aid": "rtn_data", "data": [row]}) for row in updates]
    ws.recv.side_effect = [json.dumps({"aid": "rsp_login"}), *frames, TimeoutError()]
    monkeypatch.setattr(tq, "connect", Mock(return_value=nullcontext(ws)))
    return ws


def _chart(rows, *, ready=True, instrument=CODE, symbol="IH2703"):
    return {
        "charts": {
            symbol: {
                "state": {"ins_list": instrument, "duration": tq._NS},
                "left_id": 11,
                "right_id": 12,
                "ready": ready,
                "more_data": not ready,
            }
        },
        "klines": {instrument: {str(tq._NS): {"data": rows}}},
    }


def test_batch_quote_preserves_clock_and_uses_distinct_main_symbol(monkeypatch):
    continuous = "KQ.m@CFFEX.IH"
    ws = _feed(
        monkeypatch,
        {
            "quotes": {
                CODE: QUOTE,
                continuous: dict(QUOTE, instrument_id=continuous),
            }
        },
    )
    result = tq.fetch_quotes(["IH2703", "IH0", "IH2703", "IH2713", "IF0,IC0"])
    assert set(result) == {"IH2703", "IH0"}
    assert result["IH0"]["source_time"] == QUOTE["datetime"]
    assert result["IH0"]["time"] == "2026-12-18 14:59:59"
    assert result["IH2703"]["price"] == 2726.4
    assert result["IH2703"]["oi"] == 55724
    assert result["IH2703"]["bid_size"] == 3
    assert result["IH2703"]["ask"] == 2727
    sent = [json.loads(call.args[0]) for call in ws.send.call_args_list]
    assert sent[0] == {"aid": "subscribe_quote", "ins_list": f"{CODE},{continuous}"}
    assert all(item == {"aid": "peek_message"} for item in sent[1:])


@pytest.mark.parametrize(
    "patch",
    [
        {"datetime": "2026-12-18 12:59:00"},
        {"instrument_id": "CFFEX.IC2703"},
        {"last_price": 2726.45},
        {"open_interest": 1.5},
        {"volume": -1},
        {"bid_price1": 2727.2},
        {"ask_volume1": 0},
        {"upper_limit": 2726.6},
        {"highest": None},
        {"pre_close": float("nan")},
    ],
)
def test_reject_bad_or_misattributed_snapshots(monkeypatch, patch):
    _feed(monkeypatch, {"quotes": {CODE: QUOTE | patch}})
    assert tq.fetch_quotes(["IH2703"]) == {}


def test_partial_chart_frames_merge_before_close_label_conversion(monkeypatch):
    first = dict(BAR, datetime=BAR["datetime"] - tq._NS)
    ws = _feed(
        monkeypatch,
        _chart({"12": dict(BAR, close=2727)}, ready=False),
        {
            "klines": {
                CODE: {str(tq._NS): {"data": {"11": first, "12": {"close": 2726.3999}}}}
            },
            "charts": {"IH2703": {"ready": True, "more_data": False}},
        },
    )
    bars = tq.fetch_minutes("IH2703", NOW, count=2)
    assert [b["time"] for b in bars] == ["2026-12-18 14:59:00", "2026-12-18 15:00:00"]
    assert bars[-1] == {
        "time": "2026-12-18 15:00:00",
        "open": 2726.8,
        "high": 2727.2,
        "low": 2725.4,
        "close": 2726.4,
        "volume": 326,
        "oi": 55724,
    }
    assert json.loads(ws.send.call_args_list[0].args[0]) == {
        "aid": "set_chart",
        "chart_id": "IH2703",
        "ins_list": CODE,
        "duration": tq._NS,
        "view_width": 2,
    }


def test_current_minute_excluded_no_gap_fill(monkeypatch):
    first = dict(BAR, datetime=BAR["datetime"] - 3 * tq._NS)
    _feed(monkeypatch, _chart({"11": first, "12": BAR}))
    cutoff = datetime.fromisoformat("2026-12-18T14:59:59+08:00")
    bars = tq.fetch_minutes("IH2703", cutoff)
    assert [b["time"] for b in bars] == ["2026-12-18 14:57:00"]


@pytest.mark.parametrize(
    "patch",
    [
        {"datetime": BAR["datetime"] + 3},
        {"datetime": BAR["datetime"] - tq._NS},
        {"datetime": BAR["datetime"] - 180 * tq._NS},
        {"close_oi": False},
        {"volume": 1.1},
        {"close": 2726.45},
        {"high": 2725.2},
        {"open": None},
    ],
)
def test_bad_minute_discards_chart(monkeypatch, patch):
    first = dict(BAR, datetime=BAR["datetime"] - tq._NS)
    _feed(monkeypatch, _chart({"11": first, "12": BAR | patch}))
    with pytest.raises(ValueError):
        tq.fetch_minutes("IH2703", NOW)


def test_not_ready_or_missing_ids_are_never_returned(monkeypatch):
    first = dict(BAR, datetime=BAR["datetime"] - tq._NS)
    _feed(monkeypatch, _chart({"11": first, "12": BAR}, ready=False))
    assert tq.fetch_bundle(["IH2703"], NOW) == {}
    _feed(monkeypatch, _chart({"11": first}))
    assert tq.fetch_bundle(["IH2703"], NOW) == {}


def test_failed_batch_does_not_discard_verified_sibling(monkeypatch):
    def batch(instruments, now, count):
        if "IF2703" in instruments:
            raise ValueError("timeout")
        return {"IH2703": [{"time": "2026-12-18 15:00:00"}]}

    monkeypatch.setattr(tq, "_chart_batch", batch)
    assert set(tq.fetch_bundle(["IF2703", "IH2703"], NOW)) == {"IH2703"}


def test_bad_request_rejected_before_connect(monkeypatch):
    connect = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(tq, "connect", connect)
    for symbol in ("IF2700", "IH2713", "IMXX", "AG2703", "IC0,IF0"):
        with pytest.raises(ValueError):
            tq.fetch_minutes(symbol, NOW)
    with pytest.raises(ValueError):
        tq.fetch_minutes("IH0", NOW.replace(tzinfo=None))
    with pytest.raises(ValueError):
        tq.fetch_minutes("IH0", NOW, count=1024)
    connect.assert_not_called()
    with pytest.raises(ValueError, match="超时"):
        tq.fetch_minutes("IH0", NOW)
