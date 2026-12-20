"""Daily, unlevered research signals for completed, ascending OHLC bars.

All rules start flat and use 80 observations before the first order. A close
signal is a target for the *next* bar's open. Synthetic OHLC bars with all
prices set to NAV therefore trade at the next published NAV. Futures represent
only price exposure. No roll, margin, liquidity, tax or settlement model.

References describe the underlying ideas. Lookbacks, risk thresholds, signal
confirmation, costs and execution conventions are explicit model assumptions.
"""

from datetime import date
from itertools import pairwise
from math import expm1, isfinite, sqrt
from statistics import fmean, pstdev, stdev

WARMUP = 80
YEAR = 252


def _field(label, unit, default, minimum, maximum, step=1):
    return {
        "label": label,
        "unit": unit,
        "default": default,
        "min": minimum,
        "max": maximum,
        "step": step,
    }


def _risk_fields():
    return {
        "stop_loss": _field("止损", "%", 0.0, 0, 100, 0.1),
        "take_profit": _field("止盈", "%", 0.0, 0, 1000, 0.1),
        "max_hold": _field("最长持仓", "日", 0, 0, 2520),
    }


# Channel levels exclude today's bar. Reversion needs yesterday's band too.
# Keep enough data for both during the same 80-bar warmup across all rules.
PARAMS = {
    "trend": {
        "fast_days": _field("短均线周期", "日", 20, 2, WARMUP - 1),
        "slow_days": _field("长均线周期", "日", 80, 3, WARMUP),
        "vol_cap": _field("年化波动率上限", "%", 45.0, 0.1, 300, 0.1),
        **_risk_fields(),
    },
    "breakout": {
        "entry_days": _field("突破周期", "日", 20, 2, WARMUP - 1),
        "exit_days": _field("退出周期", "日", 10, 1, WARMUP - 1),
        **_risk_fields(),
    },
    "reversion": {
        "period": _field("均线周期", "日", 20, 2, WARMUP - 1),
        "deviations": _field("标准差倍数", "倍", 2.0, 0.1, 5, 0.1),
        **_risk_fields(),
    },
}


def normalize_params(
    strategy: str, params: dict | None = None
) -> dict[str, int | float]:
    """Validate a partial JSON parameter object without coercing strings or booleans."""
    if not isinstance(strategy, str) or strategy not in PARAMS:
        raise ValueError("未知策略")
    fields = PARAMS[strategy]
    if params is None:
        params = {}
    if not isinstance(params, dict) or params.keys() - fields.keys():
        raise ValueError("策略参数格式错误或包含未知字段")
    result = {}
    for key, spec in fields.items():
        value = params.get(key, spec["default"])
        if type(value) not in (int, float) or not spec["min"] <= value <= spec["max"]:
            raise ValueError(f"{spec['label']}须在 {spec['min']} 至 {spec['max']} 之间")
        # Decimal steps of 0.1 cannot be checked with binary float modulo.
        integer = spec["step"] == 1
        if round(value, 0 if integer else 1) != value:
            raise ValueError(f"{spec['label']}的步长为 {spec['step']}")
        result[key] = int(value) if integer else float(value)
    if strategy == "trend" and result["fast_days"] >= result["slow_days"]:
        raise ValueError("短均线周期必须小于长均线周期")
    return result


STRATEGIES = {
    "trend": {
        "name": "趋势跟踪",
        "description": (
            "20 日指数加权均线高于 80 日线、且近 20 日年化波动率不超过 45% 时做多，其余时间空仓。"
            "采用论文的双均线差，自设波动率上限，省略多空组合与波动率定仓。震荡时易反复交易。"
        ),
        "reference": "https://arxiv.org/abs/2607.01550",
        "reference_title": "Kurth 等 · 趋势信号与市场微观结构（2026-07，预印本）",
    },
    "breakout": {
        "name": "通道突破",
        "description": (
            "收盘突破此前 20 日最高价时做多，跌破此前 10 日最低价时退出。"
            "通道不含当日，窗口为本工具设定。假突破与跳空可能扩大损失。"
        ),
        "reference": "https://doi.org/10.1111/j.1540-6261.1992.tb04681.x",
        "reference_title": "Brock 等 · 均线与区间突破研究（1992-12）",
    },
    "reversion": {
        "name": "均值回归",
        "description": (
            "布林下轨为 20 日均价减两倍总体标准差。前日收在下轨外，今日上涨且收回下轨与均线之间时做多。"
            "触及均线或再跌破下轨时退出。单边下跌时反弹易失效。"
        ),
        "reference": "https://cmtassociation.org/technically_speaking/technically-speaking-march-2013/",
        "reference_title": "John Bollinger · 布林带使用规则（2013-03）",
    },
}


def _validate(bars: list[dict], fee_bps: float) -> None:
    if not 0 <= fee_bps < 10_000:
        raise ValueError("单边费率需在 0 至 10000 个基点之间，不含上限")
    if len(bars) <= WARMUP:
        raise ValueError(f"至少需要 {WARMUP + 1} 条已收盘日线")
    previous = date.min
    for bar in bars:
        try:
            day = date.fromisoformat(bar["date"])
            op, high, low, close = (bar[k] for k in ("open", "high", "low", "close"))
            valid = all(isfinite(p) and p > 0 for p in (op, high, low, close))
            valid = valid and low <= min(op, close) <= max(op, close) <= high
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("日线日期或价格字段无效") from exc
        if day <= previous or not valid:
            raise ValueError("日线日期须严格递增，价格须为有效正数且在高低价之间")
        previous = day


def _rsi14(closes: list[float]) -> float:
    changes = [b - a for a, b in pairwise(closes)]
    gain = fmean(max(x, 0) for x in changes[:14])
    loss = fmean(max(-x, 0) for x in changes[:14])
    for x in changes[14:]:
        gain = (13 * gain + max(x, 0)) / 14
        loss = (13 * loss + max(-x, 0)) / 14
    return 100 * gain / (gain + loss) if gain + loss else 50.0


def _volatility(returns: list[float]) -> float:
    """Annualized sample deviation of the latest 20 simple returns, in %."""
    mean = fmean(returns)
    return 100 * sqrt(YEAR * sum((r - mean) ** 2 for r in returns) / (len(returns) - 1))


def _price(value: float) -> str:
    # Keep sub-cent precision for fund units and ETF prices.
    return f"{value:.4f}" if value < 10 else f"{value:.2f}"


def _trend(closes: list[float], returns: list[float], params: dict) -> tuple:
    # Exponential decay times, not the conventional charting EMA span.
    fast_days, slow_days = params["fast_days"], params["slow_days"]
    cap = params["vol_cap"]
    alpha_fast = -expm1(-1 / fast_days)
    alpha_slow = -expm1(-1 / slow_days)
    fast = slow = closes[0]
    signals = []
    for i, close in enumerate(closes[1:], 1):
        fast += alpha_fast * (close - fast)
        slow += alpha_slow * (close - slow)
        if i < WARMUP - 1:
            continue
        vol = _volatility(returns[i - 20 : i])
        if fast < slow:
            signals.append("bearish")
        elif fast > slow and vol <= cap:
            signals.append("bullish")
        else:
            signals.append("neutral")

    relation = "高于" if fast > slow else "低于" if fast < slow else "等于"
    reason = f"{fast_days} 日指数加权均线 {_price(fast)} {relation} {slow_days} 日线 {_price(slow)}，年化波动率 {vol:.1f}%。"
    if signals[-1] == "bullish":
        condition = (
            f"若短均线回落至长均线或以下，或年化波动率超过 {cap:g}%，模型将退出。"
        )
    elif vol > cap:
        condition = (
            f"波动率超限，先观察其能否降至 {cap:g}% 以内，同时确认短均线高于长均线。"
        )
    else:
        condition = f"等待短均线上穿长均线，且年化波动率不超过 {cap:g}%。"
    return (
        signals,
        reason,
        condition,
        {f"ewma{fast_days}": fast, f"ewma{slow_days}": slow},
    )


def _breakout(bars: list[dict], params: dict) -> tuple:
    entry, exit_days = params["entry_days"], params["exit_days"]
    signals = []
    holding = False
    for i in range(WARMUP - 1, len(bars)):
        upper = max(b["high"] for b in bars[i - entry : i])
        lower = min(b["low"] for b in bars[i - exit_days : i])
        close = bars[i]["close"]
        if close > upper:
            holding = True
        elif close < lower:
            holding = False
        signals.append(
            "bullish" if holding else "bearish" if close < lower else "neutral"
        )

    if close > upper:
        reason = f"收盘 {_price(close)} 突破此前 {entry} 日高点 {_price(upper)}。"
    elif close < lower:
        reason = f"收盘 {_price(close)} 跌破此前 {exit_days} 日低点 {_price(lower)}。"
    elif holding:
        reason = f"前期突破仍有效，收盘未跌破此前 {exit_days} 日低点 {_price(lower)}。"
    else:
        reason = f"收盘 {_price(close)} 尚未突破此前 {entry} 日高点 {_price(upper)}。"
    # The next session's channel now includes the latest completed bar.
    if holding:
        threshold = min(b["low"] for b in bars[-exit_days:])
        condition = f"下一交易日若收盘跌破 {_price(threshold)}，模型将退出。"
    else:
        threshold = max(b["high"] for b in bars[-entry:])
        condition = (
            f"观察下一交易日收盘能否突破 {_price(threshold)}，盘中触及不算确认。"
        )
    return signals, reason, condition, {f"high{entry}": upper, f"low{exit_days}": lower}


def _reversion(closes: list[float], params: dict) -> tuple:
    period, deviations = params["period"], params["deviations"]
    signals = []
    holding = False
    # Prime the previous day's band for the first possible signal.
    below = False
    for i in range(WARMUP - 2, len(closes)):
        window = closes[i + 1 - period : i + 1]
        mean = fmean(window)
        lower = mean - deviations * pstdev(window, mu=mean)
        close = closes[i]
        if close >= mean or close < lower:
            holding = False
        elif below and close > closes[i - 1]:
            holding = True
        below = close < lower
        if i >= WARMUP - 1:
            signals.append("bullish" if holding else "bearish" if below else "neutral")

    if holding:
        reason = f"收回下轨后的反弹仍有效，收盘 {_price(close)} 低于 {period} 日均价 {_price(mean)}。"
        condition = f"收盘达到 {period} 日均价或重新跌破下轨时，模型将退出。"
    elif below:
        reason = f"收盘 {_price(close)} 低于布林下轨 {_price(lower)}，尚未确认反弹。"
        condition = f"观察下一交易日能否上涨并收回下轨，同时仍低于 {period} 日均价。"
    else:
        reason = f"布林下轨 {_price(lower)}，{period} 日均价 {_price(mean)}，当前没有有效回归信号。"
        condition = "等待收盘跌破下轨后，次日上涨并收回下轨与均价之间。"
    return signals, reason, condition, {"lower_band": lower, f"ma{period}": mean}


def _apply_risk(bars, signals, params, reason, condition):
    """Adjust close targets in place before slicing the performance interval.

    Track the same next-open entries as the backtest. Prices exclude fees, and
    the entry session is held day one. After a risk exit, ignore a continuing
    bullish state until the underlying rule turns flat or bearish at least once.
    """
    stop, take, limit = (params[k] for k in ("stop_loss", "take_profit", "max_hold"))
    if not (stop or take or limit):
        return reason, condition, None

    labels = {
        "stop_loss": f"止损 {stop:g}%",
        "take_profit": f"止盈 {take:g}%",
        "max_hold": f"最长持仓 {limit} 日",
    }
    exits = []
    entry = None
    blocked = False
    for j in range(1, len(signals)):
        i = WARMUP - 1 + j
        bar = bars[i]
        if exits and exits[-1]["execute_date"] is None:
            exits[-1]["execute_date"] = bar["date"]
        if signals[j - 1] != "bullish":
            entry = None
            blocked = blocked and signals[j] == "bullish"
            if blocked:
                signals[j] = "neutral"
            continue
        if entry is None:
            entry = i
        held = i - entry + 1
        price = bars[entry]["open"]
        # Neutralize floating point roundoff exactly on e.g. a -10% close.
        change = round(100 * (bar["close"] / price - 1), 10)
        if stop and change <= -stop:
            rule = "stop_loss"
        elif take and change >= take:
            rule = "take_profit"
        elif limit and held >= limit:
            rule = "max_hold"
        else:
            continue
        blocked = signals[j] == "bullish"
        if rule == "stop_loss":
            signals[j] = "bearish"
        elif blocked:
            signals[j] = "neutral"
        exits.append(
            {
                "date": bar["date"],
                "rule": rule,
                "entry_date": bars[entry]["date"],
                "entry_open": price,
                "close": bar["close"],
                "held_days": held,
                "change_pct": change,
                "execute_date": None,
            }
        )

    if exits and exits[-1]["execute_date"] is None:
        event = exits[-1]
        reason = (
            f"持仓 {event['held_days']} 日，收盘较入场价 {_price(event['entry_open'])} "
            f"变动 {event['change_pct']:+.2f}%，触发{labels[event['rule']]}。"
        )
        condition = "模型下一交易日开盘退出。仅在基础信号重新转多后入场。"
    elif blocked:
        event = exits[-1]
        reason = (
            f"{event['date']} 触发{labels[event['rule']]}后已退出，原多头信号仍在延续。"
        )
        condition = "保持空仓，等待基础信号先结束多头状态，再次转多才入场。"
    else:
        active = "、".join(label for key, label in labels.items() if params[key])
        condition += f"持仓期间按收盘检查{active}，触发后下一交易日开盘退出。"
    return reason, condition, exits


def _backtest(bars: list[dict], signals: list[str], fee_bps: float) -> dict:
    """Signals are shifted one bar. The last one is still pending at the close.

    Both series start at 1. The benchmark holds the asset from the first
    eligible open, before costs. Each entry or exit counts as one fill.
    Open positions are marked to the final close without forced liquidation.
    """
    fee = fee_bps / 10_000
    cash = peak = 1.0
    units = drawdown = 0.0
    trades = 0
    returns = []
    equity = [{"date": bars[WARMUP - 1]["date"], "value": 1.0, "benchmark": 1.0}]
    first_open = bars[WARMUP]["open"]
    for bar, signal in zip(bars[WARMUP:], signals[:-1], strict=True):
        if signal == "bullish" and not units:
            units = cash / (bar["open"] * (1 + fee))
            cash = 0.0
            trades += 1
        elif signal != "bullish" and units:
            cash = units * bar["open"] * (1 - fee)
            units = 0.0
            trades += 1
        value = cash + units * bar["close"]
        returns.append(value / equity[-1]["value"] - 1)
        peak = max(peak, value)
        drawdown = min(drawdown, value / peak - 1)
        equity.append(
            {
                "date": bar["date"],
                "value": value,
                "benchmark": bar["close"] / first_open,
            }
        )

    # A very short sample or constant returns cannot give a meaningful estimate.
    risk = stdev(returns) if len(returns) >= 20 else 0
    sharpe = fmean(returns) / risk * sqrt(YEAR) if risk > 1e-12 else None
    return {
        "return_pct": round((equity[-1]["value"] - 1) * 100, 4),
        "benchmark_pct": round((equity[-1]["benchmark"] - 1) * 100, 4),
        "drawdown_pct": round(drawdown * 100, 4),
        "sharpe": round(sharpe, 3) if sharpe is not None else None,
        "trades": trades,
        "start": equity[0]["date"],
        "end": equity[-1]["date"],
        "equity": equity,
    }


def analyze(
    bars: list[dict],
    strategy: str = "trend",
    fee_bps: float = 10,
    *,
    days: int = 0,
    params: dict | None = None,
) -> dict:
    """Return the latest close signal and a causal backtest on the same bars.

    Only bullish carries long exposure. Neutral and bearish are both flat.
    Annualized Sharpe assumes 252 sessions, zero cash yield and risk-free rate.
    """
    params = normalize_params(strategy, params)
    _validate(bars, fee_bps)
    closes = [b["close"] for b in bars]
    returns = [b / a - 1 for a, b in pairwise(closes)]
    if strategy == "trend":
        result = _trend(closes, returns, params)
    elif strategy == "breakout":
        result = _breakout(bars, params)
    else:
        result = _reversion(closes, params)
    signals, reason, condition, extra = result
    reason, condition, exits = _apply_risk(bars, signals, params, reason, condition)
    indicators = {
        "ma20": fmean(closes[-20:]),
        "ma60": fmean(closes[-60:]),
        "rsi14": _rsi14(closes),
        "volatility": _volatility(returns[-20:]),
        **extra,
    }
    # The strategy has one continuous state. A shorter performance window
    # resets capital at its start, never the indicators or the position signal.
    if days < 0:
        raise ValueError("区间必须为非负数")
    if days:
        bars = bars[-(days + WARMUP) :]
        signals = signals[-(days + 1) :]
    backtest = _backtest(bars, signals, fee_bps)
    if exits is not None:
        backtest["risk_exits"] = [e for e in exits if e["date"] > backtest["start"]]
    return {
        "signal": signals[-1],
        "reason": reason,
        "condition": condition,
        "indicators": indicators,
        "backtest": backtest,
    }
