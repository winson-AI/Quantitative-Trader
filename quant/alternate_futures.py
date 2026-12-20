"""Read-only public Shinnytech DIFF quotes and 1-minute index futures bars.

The server sends partial updates. A chart is usable only when it reports
ready and every id in its requested window is present. The provider's main
contract series uses its own roll dates. Never splice it with another feed.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from itertools import batched, pairwise
from time import monotonic, sleep

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from . import futures_feed as schema
from .sessions import market_clock

_URL = "wss://openmd.shinnytech.com/t/md/front/mobile"
_NS = 60_000_000_000
_BAD = (ValueError, KeyError, TypeError, OverflowError, OSError, AttributeError)
_HISTORY_PAGE = 1920
_HISTORY_LIMIT = 250 * 240


def _instruments(symbols):
    return {
        symbol: f"KQ.m@CFFEX.{symbol[:2]}"
        if symbol.endswith("0") and len(symbol) == 3
        else f"CFFEX.{symbol}"
        for symbol in symbols
        if isinstance(symbol, str) and schema._SYMBOL.fullmatch(symbol)
    }


def _merge(target, patch):
    """Apply one partial DIFF document. Null removes the corresponding key."""
    for key, value in patch.items():
        if value is None:
            target.pop(key, None)
        elif isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = value


def _request(requests, ready):
    data = {}
    deadline = monotonic() + 4
    try:
        with connect(_URL, open_timeout=2, close_timeout=0.2, max_size=4_000_000) as ws:
            for request in requests:
                ws.send(json.dumps(request))
            for _ in range(32):
                remaining = deadline - monotonic()
                if remaining <= 0:
                    break
                ws.send('{"aid":"peek_message"}')
                packet = json.loads(ws.recv(timeout=remaining))
                if packet.get("aid") != "rtn_data":
                    continue
                for patch in packet["data"]:
                    for key in ("quotes", "klines", "charts"):
                        if isinstance(patch.get(key), dict):
                            _merge(data.setdefault(key, {}), patch[key])
                if ready(data):
                    break
    except (OSError, WebSocketException, TimeoutError) as exc:
        if not data:
            raise ValueError("天勤行情连接失败或超时") from exc
    except (ValueError, TypeError, AttributeError, KeyError, RecursionError) as exc:
        raise ValueError("天勤行情响应无效") from exc
    return data


def _price(price):
    # TQ k-lines can contain e.g. 2726.3999. Accept float32 noise only
    # within 0.001 of a valid 0.2 index point tick on these four products.
    raw = schema._number(price)
    tick = round(raw * 5) / 5
    if tick <= 0 or abs(tick - raw) > 0.001:
        raise ValueError("天勤价格不符合股指期货最小变动单位")
    return tick


def _minutes(chart, series, instrument, cutoff, count):
    state = chart["state"]
    if (
        chart["ready"] is not True
        or chart.get("more_data")
        or state["ins_list"] != instrument
        or state["duration"] != _NS
    ):
        raise ValueError("天勤分钟序列尚未就绪")
    left, right = chart["left_id"], chart["right_id"]
    if not (0 <= left <= right and right - left < count):
        raise ValueError("天勤分钟窗口无效")
    bars = []
    previous = None
    for i in range(left, right + 1):
        row = series[str(i)]
        ns = row["datetime"]
        if type(ns) is not int or ns % _NS or (previous is not None and previous >= ns):
            raise ValueError("天勤分钟时间或顺序无效")
        previous = ns
        # TQ labels the minute by its open. All QuantFlow feeds use close labels.
        end = datetime.fromtimestamp(ns // 1_000_000_000 + 60, schema._ZONE)
        if end > cutoff:
            continue
        text = end.replace(tzinfo=None).isoformat(" ")
        schema._timestamp(text, minute=True)
        prices = schema._ohlc(
            *(_price(row[k]) for k in ("open", "high", "low", "close"))
        )
        bars.append(
            {
                "time": text,
                **prices,
                "volume": schema._lots(row["volume"]),
                "oi": schema._lots(row["close_oi"]),
            }
        )
    return bars


def _chart_batch(instruments: dict, now: datetime, count: int) -> dict:
    requests = [
        {
            "aid": "set_chart",
            "chart_id": symbol,
            "ins_list": name,
            "duration": _NS,
            "view_width": count,
        }
        for symbol, name in instruments.items()
    ]
    data = _request(
        requests,
        lambda d: all(d.get("charts", {}).get(s, {}).get("ready") for s in instruments),
    )
    result = {}
    for symbol, name in instruments.items():
        try:
            chart = data["charts"][symbol]
            series = data["klines"][name][str(_NS)]["data"]
            result[symbol] = _minutes(chart, series, name, now, count)
        except _BAD:
            continue
    return result


def fetch_bundle(
    symbols: list[str], now: datetime, *, count: int = 1023
) -> dict[str, list[dict]]:
    """Batch charts with bounded concurrency. Omit invalid or incomplete series."""
    if now.utcoffset() is None:
        raise ValueError("当前时间缺少时区")
    if type(count) is not int or not 1 <= count <= 1023:
        raise ValueError("分钟窗口须为 1 至 1023 的整数")
    instruments = _instruments(symbols)
    if not instruments:
        return {}
    # Large replies often miss the 4 s deadline. Limit total rows per socket.
    chunks = list(batched(instruments.items(), max(1, 960 // count)))
    if len(chunks) == 1:
        return _chart_batch(instruments, now, count)
    result = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [
            pool.submit(_chart_batch, dict(chunk), now, count) for chunk in chunks
        ]
        for future in futures:
            try:
                result.update(future.result())
            except ValueError:
                # A transport error affects this batch only.
                continue
    return result


def fetch_minutes(symbol: str, now: datetime, *, count: int = 1023) -> list[dict]:
    """Ascending completed minutes for one contract, without interpolation."""
    result = fetch_bundle([symbol], now, count=count)
    if symbol not in result:
        raise ValueError("天勤未返回有效的股指期货分钟线")
    return result[symbol]


def _history_page(ws, request, data, cutoff, deadline):
    """Read the response matching this set_chart request, ignoring older frames."""
    ws.send(json.dumps(request))
    for _ in range(32):
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError
        ws.send('{"aid":"peek_message"}')
        # A historical page can take longer than 10s on a cold archive.
        # Keep the absolute connection deadline, including repeated diffs.
        packet = json.loads(ws.recv(timeout=min(25, remaining)))
        if packet.get("aid") != "rtn_data":
            continue
        for patch in packet["data"]:
            if patch.get("notify"):
                raise ValueError("天勤历史行情服务返回通知，停止请求")
            for key in ("charts", "klines"):
                if key in patch:
                    _merge(data.setdefault(key, {}), patch[key])
        chart = data.get("charts", {}).get(request["chart_id"], {})
        if not request.items() <= chart.get("state", {}).items():
            continue
        if not chart.get("ready") or chart.get("more_data"):
            continue
        instrument = request["ins_list"]
        left, right = chart["left_id"], chart["right_id"]
        width = request["view_width"]
        if type(left) is not int or type(right) is not int or left < 0:
            raise ValueError("无有效天勤历史窗口")
        if "left_kline_id" in request and left != request["left_kline_id"]:
            raise ValueError("天勤历史分页位置不符")
        if right - left + 1 != width and left != 0:
            raise ValueError("天勤历史窗口不完整")
        rows = data["klines"][instrument][str(_NS)]["data"]
        return left, right, _minutes(chart, rows, instrument, cutoff, width)
    raise ValueError("天勤历史窗口未就绪")


def _check_contiguous(bars):
    """Allow only lunch and exchange-calendar overnight gaps."""
    for prior, current in pairwise(bars):
        stamp = datetime.fromisoformat(prior["time"]).replace(tzinfo=schema._ZONE)
        if stamp.hour == 15:
            opening = market_clock("CFFEX", stamp)["next_open"]
            if not opening:
                raise ValueError("交易日历超出覆盖范围")
            stamp = datetime.fromisoformat(opening)
        elif stamp.hour == 11 and stamp.minute == 30:
            stamp = stamp.replace(hour=13, minute=0)
        expected = stamp + timedelta(minutes=1)
        if current["time"] != expected.replace(tzinfo=None).isoformat(" "):
            raise ValueError("天勤历史分钟线重复或缺失")


def fetch_history(
    symbol: str, now: datetime, count: int, *, through: str | None = None
) -> list[dict]:
    """Read up to 250 trading days of completed minutes, oldest first.

    Use one connection and one chart, moving left by explicit bar id. DIFF
    repeats and partial updates merge by id. Older contracts cannot be
    silently substituted. Only reaching id zero permits a shorter history.
    With through, position the chart at that session's exact closing bar.
    """
    if not isinstance(symbol, str) or not schema._SYMBOL.fullmatch(symbol):
        raise ValueError("股指期货代码无效")
    if now.utcoffset() is None:
        raise ValueError("当前时间缺少时区")
    if type(count) is not int or not 1 <= count <= _HISTORY_LIMIT:
        raise ValueError(f"历史分钟窗口须为 1 至 {_HISTORY_LIMIT} 的整数")
    instrument = _instruments([symbol])[symbol]
    request = {
        "aid": "set_chart",
        "chart_id": symbol,
        "ins_list": instrument,
        "duration": _NS,
    }
    cutoff = now
    if through is not None:
        cutoff = schema._timestamp(f"{through} 15:00:00", minute=True)
        if cutoff > now:
            raise ValueError("天勤截止日期无效或尚未收盘")
        # DIFF's focus is an opening time, at a zero-based in-page position.
        request["focus_datetime"] = (int(cutoff.timestamp()) - 60) * 1_000_000_000
        request["focus_position"] = min(_HISTORY_PAGE, count) - 1
    deadline = monotonic() + max(45, count / 480)
    data, pages = {}, []
    left = None
    needed = count
    try:
        with connect(_URL, open_timeout=3, close_timeout=0.2, max_size=4_000_000) as ws:
            # Include headroom for a still-open minute and a recent past cutoff.
            for _ in range(_HISTORY_LIMIT // _HISTORY_PAGE + 3):
                width = min(_HISTORY_PAGE, needed)
                if left is not None:
                    if monotonic() + 0.2 >= deadline:
                        raise TimeoutError
                    sleep(0.2)
                    width = min(left, _HISTORY_PAGE if not pages[-1] else width)
                    request.pop("focus_datetime", None)
                    request.pop("focus_position", None)
                    request["left_kline_id"] = left - width
                request["view_width"] = width
                start, end, page = _history_page(ws, request, data, cutoff, deadline)
                if (
                    through is not None
                    and left is None
                    and (not page or page[-1]["time"] != f"{through} 15:00:00")
                ):
                    raise ValueError("天勤历史窗口未覆盖指定收盘时间")
                if left is not None and end != left - 1:
                    raise ValueError("天勤历史分页不连续")
                pages.append(page)
                needed -= len(page)
                left = start
                if needed <= 0 or left == 0:
                    break
            else:
                raise ValueError("天勤历史行情超出可回溯范围")
    except (OSError, WebSocketException) as exc:
        raise ValueError("天勤历史行情连接失败或超时") from exc
    except (
        KeyError,
        TypeError,
        AttributeError,
        OverflowError,
        RecursionError,
        json.JSONDecodeError,
    ) as exc:
        raise ValueError("天勤历史分钟线数据无效") from exc
    bars = [b for page in reversed(pages) for b in page][-count:]
    _check_contiguous(bars)
    return bars


def _quote(symbol, instrument, row):
    stamp = datetime.fromisoformat(row["datetime"])
    if stamp.tzinfo is not None or row["instrument_id"] != instrument:
        raise ValueError("天勤快照代码或时区错误")
    # Preserve fractional provider time. Never re-stamp a quote with receipt time.
    text = stamp.replace(microsecond=0).isoformat(" ")
    schema._timestamp(text)
    prices = schema._ohlc(
        *(_price(row[k]) for k in ("open", "highest", "lowest", "last_price")),
        name="price",
    )
    lower, upper = _price(row["lower_limit"]), _price(row["upper_limit"])
    if not lower <= prices["low"] <= prices["high"] <= upper or lower >= upper:
        raise ValueError("天勤报价超出涨跌停范围")
    book = {}
    for side in ("bid", "ask"):
        size = schema._lots(row[f"{side}_volume1"])
        price = row.get(f"{side}_price1")
        if not size and price in (None, 0):
            price = 0.0
        else:
            price = _price(price)
            if not size or not lower <= price <= upper:
                raise ValueError("天勤盘口无效")
        book[side] = price
        book[f"{side}_size"] = size
    if book["ask"] and book["bid"] > book["ask"]:
        raise ValueError("天勤盘口倒挂")
    return {
        "symbol": symbol,
        "time": text,
        "source_time": row["datetime"],
        **prices,
        **book,
        "prev_close": _price(row["pre_close"]),
        "volume": schema._lots(row["volume"]),
        "oi": schema._lots(row["open_interest"]),
        "lower_limit": lower,
        "upper_limit": upper,
    }


def fetch_quotes(symbols: list[str]) -> dict[str, dict]:
    """Read one batch of snapshots. Freshness is checked by the calling monitor."""
    instruments = _instruments(symbols)
    if not instruments:
        return {}
    request = {"aid": "subscribe_quote", "ins_list": ",".join(instruments.values())}
    data = _request(
        [request],
        lambda d: all(
            d.get("quotes", {}).get(name, {}).get("datetime")
            for name in instruments.values()
        ),
    )
    result = {}
    for symbol, name in instruments.items():
        try:
            result[symbol] = _quote(symbol, name, data["quotes"][name])
        except _BAD:
            continue
    return result
