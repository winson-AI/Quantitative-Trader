"""Closed-minute research for CFFEX index futures. No orders or live quotes.

All timestamps are Beijing minute CLOSE labels. The caller verifies that bars
are completed, the contract is current, and five minutes remain before using
a snapshot as a live forecast. Scores are hand-set evidence weights, never
probabilities. Minute HLC3 times volume is only an approximation to tick VWAP.
"""

from datetime import datetime, time, timedelta
from math import isfinite
from statistics import fmean

WARMUP = 20
HORIZON = 5
THRESHOLD = 50


def _segments(bars: list[dict]) -> list[list[dict]]:
    """Keep gaps visible. Never join observations across a missing minute."""
    groups = []
    previous = None
    for bar in bars:
        try:
            stamp = datetime.fromisoformat(bar["time"])
            numbers = [bar[k] for k in ("open", "high", "low", "close", "volume", "oi")]
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("分钟线缺少字段或时间格式有误") from exc
        wall = stamp.time()
        if (
            stamp.tzinfo is not None
            or stamp.isoformat(" ") != bar["time"]
            or stamp.second
            or stamp.microsecond
            or not (
                time(9, 31) <= wall <= time(11, 30) or time(13, 1) <= wall <= time(15)
            )
            or (previous is not None and stamp <= previous)
        ):
            raise ValueError(
                "分钟线须按北京时间收盘时刻严格递增，且在股指期货交易时段内"
            )
        if any(type(v) not in (float, int) or not isfinite(v) for v in numbers):
            raise ValueError("分钟行情须为有限数值")
        opening, high, low, close, volume, oi = numbers
        if (
            not (0 < low <= min(opening, close) <= max(opening, close) <= high)
            or min(volume, oi) < 0
        ):
            raise ValueError("分钟线价格、成交量或持仓量无效")
        if previous is None or stamp - previous != timedelta(minutes=1):
            groups.append([])
        groups[-1].append(bar)
        previous = stamp
    return groups


def _direction(diff: float, band: float = 0) -> int:
    return 1 if diff > band else -1 if diff < -band else 0


def _score(segment: list[dict]) -> dict:
    """Score a single uninterrupted segment, through its final close only."""
    if len(segment) < WARMUP or not segment[-1]["volume"]:
        message = (
            f"本段仅有 {len(segment)} 根连续分钟线，需满 {WARMUP} 根。"
            if len(segment) < WARMUP
            else "最新一分钟没有成交，暂不判断方向。"
        )
        return {
            "ready": False,
            "side": "flat",
            "score": 0,
            "reason": message,
            "factors": [],
            "levels": [],
        }

    latest = segment[-1]
    close = latest["close"]
    prior = segment[-16:-1]
    high = max(b["high"] for b in prior)
    low = min(b["low"] for b in prior)
    vwap = sum((b["high"] + b["low"] + b["close"]) * b["volume"] for b in segment) / (
        3 * sum(b["volume"] for b in segment)
    )
    # Compare price differences with recent minute noise in index points.
    true_range = fmean(
        max(b["high"], a["close"]) - min(b["low"], a["close"])
        for a, b in zip(segment[-15:-1], segment[-14:], strict=True)
    )
    band = max(0.25 * true_range, 1e-9)
    spread = fmean(b["close"] for b in segment[-5:]) - fmean(
        b["close"] for b in segment[-15:]
    )
    breakout = 1 if close > high else -1 if close < low else 0
    change = close - segment[-6]["close"]
    direction = _direction(change, band)
    base_vol = fmean(b["volume"] for b in segment[-20:-5])
    ratio = fmean(b["volume"] for b in segment[-5:]) / base_vol if base_vol else None
    oi_delta = latest["oi"] - segment[-6]["oi"]
    # Volume and open interest only confirm a price move, neither identifies
    # buyer/seller intent or predicts direction on its own.
    components = [
        ("均线差 MA5−15", f"{spread:+.2f} 点", 30 * _direction(spread, band)),
        (
            "分段均价偏离",
            f"{close - vwap:+.2f} 点",
            20 * _direction(close - vwap, band),
        ),
        (
            "15 分钟突破",
            {1: "突破上沿", -1: "跌破下沿", 0: "区间内"}[breakout],
            25 * breakout,
        ),
        (
            "5 分钟量比",
            f"{ratio:.2f} 倍" if ratio is not None else "无基准量",
            15 * direction if ratio is not None and ratio >= 1.2 else 0,
        ),
        (
            "5 分钟持仓变化",
            f"{oi_delta:+.0f} 手",
            10 * direction if oi_delta > 0 else 0,
        ),
    ]
    score = sum(points for _, _, points in components)
    side = "long" if score >= THRESHOLD else "short" if score <= -THRESHOLD else "flat"
    verdict = {
        "long": "偏多",
        "short": "偏空",
        "flat": f"未达 ±{THRESHOLD} 分，暂观望",
    }[side]
    return {
        "ready": True,
        "side": side,
        "score": score,
        "reason": f"近 5 分钟变动 {change:+.2f} 点，综合 {score:+d} 分，{verdict}。",
        "factors": [
            {"name": name, "value": value, "points": points}
            for name, value, points in components
        ],
        "levels": [
            {"name": "前 15 分钟高点", "price": high},
            {"name": "分段 VWAP 估算", "price": round(vwap, 4)},
            {"name": "前 15 分钟低点", "price": low},
        ],
    }


def analyze(bars: list[dict]) -> dict:
    """Return a historical snapshot at the latest completed minute."""
    groups = _segments(bars)
    segment = groups[-1] if groups else []
    result = _score(segment)
    alerts = []
    if result["ready"]:
        # Compare to the previous 15 minutes, excluding the bar being tested.
        bar = segment[-1]
        baseline = segment[-16:-1]
        volume = fmean(b["volume"] for b in baseline)
        ranges = [
            max(b["high"], a["close"]) - min(b["low"], a["close"])
            for a, b in zip(segment[-17:-2], baseline, strict=True)
        ]
        move = bar["close"] - baseline[-1]["close"]
        oi = segment[-6]["oi"]
        if volume and bar["volume"] >= 3 * volume:
            alerts.append(
                {
                    "key": "volume",
                    "text": f"单分钟成交量为前 15 分钟均量的 {bar['volume'] / volume:.1f} 倍",
                }
            )
        if fmean(ranges) and abs(move) >= 3 * fmean(ranges):
            alerts.append(
                {
                    "key": "jump",
                    "text": f"单分钟变动 {move:+.1f} 点，达到前 15 分钟平均真实波幅的 3 倍或以上",
                }
            )
        if oi and abs(bar["oi"] - oi) >= oi * 0.01:
            alerts.append(
                {
                    "key": "interest",
                    "text": f"5 分钟持仓变化 {(bar['oi'] / oi - 1) * 100:+.2f}%",
                }
            )
    return {**result, "alerts": alerts}


def replay(bars: list[dict], cost: float) -> dict:
    """Evaluate non-overlapping five-minute windows, starting at close 20.

    Each side uses next minute open through fifth minute close, less a single
    round-trip cost in index points. Windows include flat decisions. A missing
    entry/exit print gives no simulated fill. Net points ignore leverage,
    order-book depth and contract multipliers.
    """
    if type(cost) not in (int, float) or not isfinite(cost) or cost < 0:
        raise ValueError("单次往返成本须为非负点数")
    stats = {side: {"samples": 0, "wins": 0, "net": 0.0} for side in ("long", "short")}
    windows = 0
    days = set()
    for segment in _segments(bars):
        for end in range(WARMUP, len(segment) - HORIZON + 1, HORIZON):
            windows += 1
            days.add(segment[end - 1]["time"][:10])
            side = _score(segment[:end])["side"]
            entry, exit_bar = segment[end], segment[end + HORIZON - 1]
            if side == "flat" or not entry["volume"] or not exit_bar["volume"]:
                continue
            move = exit_bar["close"] - entry["open"]
            net = round((move if side == "long" else -move) - cost, 8)
            stats[side]["samples"] += 1
            stats[side]["wins"] += int(net > 0)
            stats[side]["net"] = round(stats[side]["net"] + net, 8)

    return {
        **stats,
        "samples": stats["long"]["samples"] + stats["short"]["samples"],
        "wins": stats["long"]["wins"] + stats["short"]["wins"],
        "net": round(stats["long"]["net"] + stats["short"]["net"], 8),
        "windows": windows,
        "days": len(days),
        "asof": bars[-1]["time"] if bars else None,
    }
