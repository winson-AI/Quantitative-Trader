"""Offline tests for one paged, read-only TQ DIFF chart."""

import json
from contextlib import nullcontext
from datetime import datetime
from unittest.mock import Mock

import pytest

from quant import alternate_futures as tq

NOW = datetime.fromisoformat("2026-12-18T07:00:00Z")


def _row(text):
    opened = datetime.fromisoformat(text + "+08:00")
    return {
        "datetime": int(opened.timestamp()) * 1_000_000_000,
        "open": 2726.8,
        "high": 2727.2,
        "low": 2725.3999,
        "close": 2726.3999,
        "close_oi": 55724,
        "volume": 326,
    }


def _frame(left, right, rows, *, width=2, symbol="IH0", anchor=None, ready=True):
    name = "KQ.m@CFFEX.IH" if symbol == "IH0" else "CFFEX.IH2612"
    request = {
        "aid": "set_chart",
        "ins_list": name,
        "chart_id": symbol,
        "duration": tq._NS,
        "view_width": width,
    }
    if anchor is not None:
        request["left_kline_id"] = anchor
    return {
        "charts": {
            symbol: {
                "left_id": left,
                "right_id": right,
                "state": request,
                "ready": ready,
                "more_data": not ready,
            }
        },
        "klines": {name: {str(tq._NS): {"data": {str(i): r for i, r in rows.items()}}}},
    }


def _wire(monkeypatch, *frames):
    ws = Mock()
    encoded = [json.dumps({"aid": "rtn_data", "data": [f]}) for f in frames]
    ws.recv.side_effect = [json.dumps({"aid": "rsp_login"}), *encoded, TimeoutError()]
    monkeypatch.setattr(tq, "connect", Mock(return_value=nullcontext(ws)))
    monkeypatch.setattr(tq, "sleep", Mock())
    monkeypatch.setattr(tq, "_HISTORY_PAGE", 2)
    return ws


def _at(minute):
    return _row(f"2026-12-18 14:{minute}:00")


@pytest.mark.parametrize("symbol", ["IH0", "IH2612"])
def test_page_backwards_one_socket_merge_diffs_and_ignore_stale_chart(
    monkeypatch, symbol
):
    first = _frame(8, 9, {8: _at(58), 9: _at(59)}, symbol=symbol)
    ws = _wire(
        monkeypatch,
        first,
        first,
        _frame(6, 7, {7: _at(57)}, anchor=6, symbol=symbol, ready=False),
        _frame(6, 7, {6: _at(56), 7: {"volume": 150}}, anchor=6, symbol=symbol),
        _frame(5, 5, {5: _at(55)}, width=1, anchor=5, symbol=symbol),
    )
    history = tq.fetch_history(symbol, NOW, 5)
    assert len(history) == 5
    assert history[0]["time"] == "2026-12-18 14:56:00"
    assert history[-1]["time"] == "2026-12-18 15:00:00"
    assert history[2]["volume"] == 150
    assert all(b["close"] == 2726.4 for b in history)
    tq.connect.assert_called_once()
    assert tq.sleep.call_count == 2
    sent = [json.loads(call.args[0]) for call in ws.send.call_args_list]
    assert all(r["aid"] in ("set_chart", "peek_message") for r in sent)
    requests = [r for r in sent if r["aid"] == "set_chart"]
    assert [r.get("left_kline_id") for r in requests] == [None, 6, 5]
    assert [r["view_width"] for r in requests] == [2, 2, 1]


def test_skip_open_minute_and_fetch_one_more_completed_bar(monkeypatch):
    _wire(
        monkeypatch,
        _frame(5, 6, {5: _at(58), 6: _at(59)}),
        _frame(4, 4, {4: _at(57)}, width=1, anchor=4),
    )
    history = tq.fetch_history(
        "IH0", datetime.fromisoformat("2026-12-18T14:59:30+08:00"), 2
    )
    assert [b["time"] for b in history] == [
        "2026-12-18 14:58:00",
        "2026-12-18 14:59:00",
    ]


def test_new_listing_stops_exactly_at_zero(monkeypatch):
    _wire(
        monkeypatch,
        _frame(1, 2, {1: _at(58), 2: _at(59)}),
        _frame(0, 0, {0: _at(57)}, width=1, anchor=0),
    )
    bars = tq.fetch_history("IH0", NOW, 14400)
    assert len(bars) == 3
    assert bars[0]["time"] == "2026-12-18 14:58:00"


def test_historical_close_anchor_then_exact_id_without_newer_days(monkeypatch):
    day = "2026-09-10"
    rows = {i: _row(f"{day} 14:{i + 56}:00") for i in range(4)}
    first = _frame(2, 3, {2: rows[2], 3: rows[3]}, symbol="IH2612")
    first["charts"]["IH2612"]["state"].update(
        focus_datetime=rows[3]["datetime"], focus_position=1
    )
    ws = _wire(
        monkeypatch,
        first,
        _frame(0, 1, {0: rows[0], 1: rows[1]}, symbol="IH2612", anchor=0),
    )
    bars = tq.fetch_history("IH2612", NOW, 122 * 240, through=day)
    assert len(bars) == 4  # Listing began at id 0.
    assert bars[0]["time"] == f"{day} 14:57:00"
    assert bars[-1]["time"] == f"{day} 15:00:00"
    sent = [json.loads(call.args[0]) for call in ws.send.call_args_list]
    initial, earlier = [r for r in sent if r["aid"] == "set_chart"]
    assert initial["focus_datetime"] == rows[3]["datetime"]
    assert initial["focus_position"] == 1
    assert earlier["left_kline_id"] == 0
    assert not {"focus_datetime", "focus_position"} & earlier.keys()


def test_provider_ignoring_historical_focus_is_rejected(monkeypatch):
    frame = _frame(0, 1, {0: _at(58), 1: _at(59)})
    frame["charts"]["IH0"]["state"].update(
        focus_datetime=_row("2026-12-16 14:59:00")["datetime"], focus_position=1
    )
    _wire(monkeypatch, frame)
    with pytest.raises(ValueError, match="收盘时间"):
        tq.fetch_history("IH0", NOW, 2, through="2026-12-16")


def test_invalid_historical_close_never_opens_socket(monkeypatch):
    _wire(monkeypatch)
    for through in ("", "2026-12-12", "2026-12-21", "2026-12-18"):
        with pytest.raises(ValueError):
            tq.fetch_history(
                "IF0",
                datetime.fromisoformat("2026-12-18T06:59:59Z"),
                240,
                through=through,
            )
    tq.connect.assert_not_called()


@pytest.mark.parametrize(
    ("prior", "following"),
    [
        ("2026-12-17 11:29:00", "2026-12-17 13:00:00"),
        ("2026-12-11 14:59:00", "2026-12-14 09:30:00"),
        ("2026-09-30 14:59:00", "2026-10-08 09:30:00"),
    ],
)
def test_exchange_breaks_are_valid(monkeypatch, prior, following):
    _wire(monkeypatch, _frame(8, 9, {8: _row(prior), 9: _row(following)}))
    assert len(tq.fetch_history("IH0", NOW, 2)) == 2


@pytest.mark.parametrize(
    "earlier",
    [
        _frame(6, 7, {6: _at(55), 7: _at(56)}, anchor=6),  # gap
        _frame(6, 7, {6: _at(57), 7: _at(58)}, anchor=6),  # timestamp overlap
        _frame(5, 6, {5: _at(56), 6: _at(57)}, anchor=6),  # wrong anchor
        _frame(6, 7, {7: _at(57)}, anchor=6),  # missing id
        _frame(6, 7, {6: _at(56), 7: _at(57)}, anchor=6, ready=False),
        _frame(6, 7, {6: _at(56), 7: _at(57)}, anchor=6, symbol="IH2612"),
        {"notify": {"notice": {"content": "temporarily unavailable"}}},
    ],
)
def test_no_partial_history_on_page_error(monkeypatch, earlier):
    _wire(monkeypatch, _frame(8, 9, {8: _at(58), 9: _at(59)}), earlier)
    with pytest.raises(ValueError):
        tq.fetch_history("IH0", NOW, 4)


def test_missing_entire_session_is_rejected(monkeypatch):
    _wire(
        monkeypatch,
        _frame(
            8,
            9,
            {
                8: _row("2026-12-16 14:59:00"),
                9: _row("2026-12-18 09:30:00"),
            },
        ),
    )
    with pytest.raises(ValueError, match="缺失"):
        tq.fetch_history("IH0", NOW, 2)


def test_total_deadline_and_no_retry_on_timeout(monkeypatch):
    ws = _wire(monkeypatch)
    monkeypatch.setattr(tq, "monotonic", Mock(side_effect=[100.0, 146.0]))
    with pytest.raises(ValueError, match="超时"):
        tq.fetch_history("IH0", NOW, 2)
    tq.connect.assert_called_once()
    ws.recv.assert_not_called()


def test_cold_history_page_has_room_but_never_extends_the_total_deadline(monkeypatch):
    ws = _wire(monkeypatch, _frame(0, 1, {0: _at(58), 1: _at(59)}))
    monkeypatch.setattr(tq, "monotonic", Mock(side_effect=[100.0, 100.0, 140.0]))
    assert len(tq.fetch_history("IH0", NOW, 2)) == 2
    assert [c.kwargs["timeout"] for c in ws.recv.call_args_list] == [25, 5]


def test_invalid_arguments_do_not_open_socket(monkeypatch):
    _wire(monkeypatch)
    for n in (0, -10, 1.5, tq._HISTORY_LIMIT + 1, True):
        with pytest.raises(ValueError):
            tq.fetch_history("IF0", NOW, n)
    for s in ("AG0", "IF2613", "IF0,IC0"):
        with pytest.raises(ValueError):
            tq.fetch_history(s, NOW, 50)
    with pytest.raises(ValueError):
        tq.fetch_history("IF0", NOW.replace(tzinfo=None), 50)
    tq.connect.assert_not_called()
