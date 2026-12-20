"""Round-trip costs in CNY for an isolated CFFEX index-futures position.

Rates are per 10,000 of traded value. The 2026-12-16 example uses the normal
rate for opening and closing historical positions, with a separate day-close
rate. https://www.bocifco.com/newsinfo.aspx?cid=7&id=49925
"""

from math import fsum, isfinite

from . import regime

DEFAULT = {**regime.DEFAULT, "overnight": 0.92}
_MONEY = ("gross", "fees", "slippage", "net", "stress")
_FIELDS = (*_MONEY, "feeZeroSlip", "slipStep")


def validate_fees(fees):
    """Require an explicit historical close rate, even for intraday fills."""
    if not isinstance(fees, dict) or fees.keys() != DEFAULT.keys():
        raise ValueError("需要独立的开仓、平今、平昨费率以及每跳点数和单边滑点")
    overnight = fees["overnight"]
    if (
        type(overnight) not in (float, int)
        or not isfinite(overnight)
        or not 0 < overnight <= 100
    ):
        raise ValueError("平昨费率必须在万分之 0 到 100 之间且大于 0")
    regime.validate_fees({k: fees[k] for k in regime.DEFAULT})
    return dict(fees)


def _units(multiplier, lots):
    if type(lots) is not int or lots < 1:
        raise ValueError("成交手数须为正整数")
    if (
        type(multiplier) not in (int, float)
        or not isfinite(multiplier)
        or multiplier <= 0
    ):
        raise ValueError("合约乘数须为有限正数")


def fill(side, entry, exit_price, overnight: bool, fees, multiplier, lots=1):
    """Charge each leg on its adverse fill price. Money fields include all lots.

    overnight indicates a historical position for fee purposes. The caller
    must resolve this by trading date and position inventory before settlement.
    """
    validate_fees(fees)
    _units(multiplier, lots)
    if type(overnight) is not bool or side not in regime.SIDES:
        raise ValueError("方向或平昨标识无效")
    sign = 1 if side == "long" else -1
    tick = fees["tick"]
    slip = fees["slip"] * tick
    if any(
        type(p) not in (float, int) or not isfinite(p) or p <= 0
        for p in (entry, exit_price)
    ):
        raise ValueError("开平仓价格须为有限正数")
    if min(entry + sign * (slip + tick), exit_price - sign * (slip + tick)) <= 0:
        raise ValueError("施加压力滑点后的价格须为正")
    scale = multiplier * lots
    opening = fees["open"] * scale / 10000
    closing = fees["overnight" if overnight else "close"] * scale / 10000
    open_fee = (entry + sign * slip) * opening
    close_fee = (exit_price - sign * slip) * closing
    gross = sign * (exit_price - entry) * scale
    expense = open_fee + close_fee
    drag = 2 * slip * scale
    # Every additional adverse tick on both legs changes both commissions.
    fee_change = sign * tick * (opening - closing)
    step = 2 * tick * scale + fee_change
    net = gross - expense - drag
    return {
        "lots": lots,
        "multiplier": multiplier,
        "overnight": overnight,
        "gross": round(gross, 8),
        "fees": round(expense, 8),
        "slippage": round(drag, 8),
        "openFee": round(open_fee, 8),
        "closeFee": round(close_fee, 8),
        "net": round(net, 8),
        "stress": round(net - step, 8),
        "stressFees": round(expense + fee_change, 8),
        "stressSlippage": round(drag + 2 * tick * scale, 8),
        "feeZeroSlip": round(entry * opening + exit_price * closing, 8),
        "slipStep": round(step, 8),
    }


def analysis(rows):
    """Keep entry/exit paths and sizes fixed. Ratios are fractions, not percents.

    Points are per lot. Remove each contract's multiplier before combining
    points. A negative fee/slippage ceiling is economically unattainable.
    """
    rows = list(rows)
    for r in rows:
        _units(r["multiplier"], r["lots"])
        for k in _FIELDS:
            v = r[k]
            if type(v) not in (float, int) or not isfinite(v):
                raise ValueError("成交金额须为有限数值")
        if min(r["fees"], r["slippage"], r["feeZeroSlip"]) < 0 or r["slipStep"] <= 0:
            raise ValueError("费用或滑点增量无效")

    lots = sum(r["lots"] for r in rows)
    sums = {k: round(fsum(r[k] for r in rows), 8) for k in _FIELDS}

    def points(*keys):
        if not lots:
            return None
        return round(fsum(r[k] / r["multiplier"] for r in rows for k in keys) / lots, 8)

    cost = round(sums["fees"] + sums["slippage"], 8)
    cap = round(sums["gross"] - sums["slippage"], 8)
    zero = round(sums["gross"] - sums["feeZeroSlip"], 8)
    net_pts = points("net")
    return {
        "samples": len(rows),
        "lots": lots,
        **sums,
        "cost": cost,
        "grossPts": points("gross"),
        "costPts": points("fees", "slippage"),
        "feePts": points("fees"),
        "slippagePts": points("slippage"),
        "netPts": net_pts,
        "stressPts": points("stress"),
        "needPts": max(0.0, -net_pts) if lots else None,
        "feeCap": cap if lots else None,
        "feeRatio": cap / sums["fees"] if sums["fees"] else None,
        "slipCapTicks": zero / sums["slipStep"] if sums["slipStep"] else None,
        "coverage": sums["gross"] / cost if cost else None,
        "zeroSlipNet": zero,
        "zeroFeeNet": cap,
    }


def prior(stats, side, fees, multiplier):
    """Recover the cost line from one homogeneous, intraday risk-2 book.

    Only the offset-driven commission change depends on direction. Total
    slippage identifies lots even when the original size varied by trade.
    """
    regime.validate_fees(fees)
    _units(multiplier, 1)
    n = stats["samples"]
    if side not in regime.SIDES or type(n) is not int or n < 0:
        raise ValueError("方向或历史样本笔数不正确")
    if any(
        type(stats[k]) not in (float, int) or not isfinite(stats[k]) for k in _MONEY
    ):
        raise ValueError("历史金额须为有限数值")
    if n == 0:
        if any(stats[k] for k in _MONEY):
            raise ValueError("无交易的方向不应产生金额")
        return {**analysis([]), **stats}
    tick, slip = fees["tick"], fees["slip"]
    exact = stats["slippage"] / (2 * tick * slip * multiplier)
    lots = round(exact)
    if lots < n or abs(lots - exact) > 1e-8:
        raise ValueError("总滑点与历史成交手数不匹配")
    scale = multiplier * lots
    sign = 1 if side == "long" else -1
    change = sign * tick * scale * (fees["open"] - fees["close"]) / 10000
    row = {
        **stats,
        "lots": lots,
        "multiplier": multiplier,
        "feeZeroSlip": stats["fees"] - slip * change,
        "slipStep": 2 * tick * scale + change,
    }
    return {**analysis([row]), **stats}
