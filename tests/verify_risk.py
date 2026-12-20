"""Offline risk-archive replay. Only explicitly requested new export files are written."""

import argparse
import csv
import json
import sqlite3
from datetime import datetime
from itertools import groupby, pairwise
from pathlib import Path

from quant import cffex, learning_data, resonance, risk, store, twoday
from quant import regime_service as svc

HEADER = [
    "品种",
    "月份合约",
    "方向",
    "区间",
    "窗口",
    "参数",
    "策略",
    "信号时间",
    "退出时间",
    "最长持有到",
    "退出原因",
    "手数",
    "每点元",
    "模拟入场",
    "模拟退出",
    "初始止损",
    "初始目标",
    "退出时止损",
    "退出时目标",
    "每手压力止损风险元",
    "每手名义金额元",
    "毛利元",
    "手续费元",
    "滑点元",
    "净利元",
    "压力手续费元",
    "压力滑点元",
    "压力净利元",
    "最不利价",
    "最不利净利元",
    "期初权益元",
    "持仓前权益峰值元",
    "期末权益元",
    "持仓最大回撤元",
    "持仓最大回撤百分比",
    "风控连亏计数",
    "触发熔断",
    "暂停至含当日",
    "触发停机",
    "趋势效率",
    "波幅比",
    "量比",
]


def check(ok, label):
    if not ok:
        raise AssertionError(label)


def read(db, area, key):
    row = db.execute(
        "SELECT value FROM records WHERE area=? AND key=?", (area, key)
    ).fetchone()
    check(row, f"missing {area}/{key}")
    return json.loads(row[0])


def costs(entry, price, sign, fees):
    """Recalculate both scenarios in points, independently of regime.trade."""
    slip = fees["tick"] * fees["slip"]
    stress = slip + fees["tick"]

    def commission(offset):
        opening = entry + sign * offset
        closing = price - sign * offset
        return (opening * fees["open"] + closing * fees["close"]) / 10000

    gross = round(sign * (price - entry), 8)
    paid = round(commission(slip), 8)
    return {
        "gross": gross,
        "fees": paid,
        "slippage": round(2 * slip, 8),
        "net": round(gross - paid - 2 * slip, 8),
        "stress": round(gross - commission(stress) - 2 * stress, 8),
        "stressFee": commission(stress),
        "stressSlip": 2 * stress,
    }


def lots_for(account, position, fees, mult):
    """Use entry data only. Do not call the engine's position sizing function."""
    entry, sign = position["entry"], position["sign"]
    loss = -costs(entry, position["initialStop"], sign, fees)["stress"] * mult
    notional = (entry + sign * fees["tick"] * (fees["slip"] + 1)) * mult
    if account["halted"] or position["time"][:10] <= account["blockedUntil"]:
        return 0, loss, notional
    cash, peak = account["equity"], account["peak"]
    lots = min(
        risk.MAX_LOTS,
        int(min(cash, risk.CAPITAL) / notional),
        int(cash * risk.RISK / loss),
    )
    if account["streak"] >= 2 or cash <= 0.99 * peak:
        lots //= 2
    room = int((cash - peak * (1 - risk.LIMIT)) / loss)
    return max(0, min(lots, room)), loss, notional


def path(position, seg, i):
    """Check stops active at the start of a minute and the worst pre-exit mark."""
    sign = position["sign"]
    adverse = position["entry"]
    extreme = "low" if sign > 0 else "high"
    worst = min if sign > 0 else max
    for j in range(i, len(seg)):
        b = seg[j]
        hit = resonance.touch(position, b) if b["volume"] else None
        if hit:
            price, reason = hit
            # The end-of-horizon close follows the full bar. A target opening
            # gap exits immediately. An intrabar stop exits at that stop price.
            target_inside = (
                reason == "目标止盈" and sign * (b["open"] - position["target"]) < 0
            )
            if reason == "到期平仓" or target_inside:
                adverse = worst(adverse, b[extreme])
            return price, b["time"], reason, worst(adverse, price)
        check(b["time"] < position["due"], "missing expiry fill")
        if b["volume"]:
            adverse = worst(adverse, b[extreme])
        resonance.ratchet(position, b, seg[j - 1]["close"])
    raise AssertionError("open position at session end")


def settle(account, r, p, seg, i, fees, mult, lots, loss, notional):
    """Independently carry realized equity, peak, circuit breakers and stops."""
    t = p["time"]
    price, stamp, reason, adverse = path(p, seg, i)
    for key in (
        "time",
        "entry",
        "kind",
        "due",
        "side",
        "initialStop",
        "initialTarget",
        "stop",
        "target",
    ):
        check(r[key] == p[key], f"{t} {key}")
    values = costs(p["entry"], price, p["sign"], fees)
    values["worst"] = costs(p["entry"], adverse, p["sign"], fees)["net"]
    amounts = {k: round(v * mult * lots, 6) for k, v in values.items()}
    cash, peak = account["equity"], account["peak"]
    low = cash + amounts["worst"]
    equity = round(cash + amounts["net"], 6)
    streak = account["streak"] + 1 if amounts["net"] < 0 else 0
    until = ""
    if streak >= 3:
        following = twoday.next_date("CFFEX", t[:10])
        until = twoday.sessions("CFFEX", following)[0] if following else "9999-12-31"
    halted = low <= peak * (1 - risk.LIMIT)
    dd_pct = 100 * (peak - low) / peak
    expected = {
        "lots": lots,
        "riskPerLot": loss,
        "notional": notional,
        "multiplier": mult,
        "exit": price,
        "exitTime": stamp,
        "exitReason": reason,
        "adverse": adverse,
        "equity": equity,
        "lossStreak": streak,
        "breaker": bool(until),
        "blockedUntil": until,
        "halted": halted,
        "ddPct": dd_pct,
        "filtered": False,
        **{
            k: amounts[k]
            for k in ("gross", "fees", "slippage", "net", "stress", "worst")
        },
    }
    for key, value in expected.items():
        check(r[key] == value, f"{t} {key}: {r[key]} != {value}")
    account.update(
        equity=equity,
        peak=max(equity, peak),
        streak=0 if until else streak,
        blockedUntil=until,
        halted=halted,
    )
    return [
        r["rule"],
        r["kind"],
        t,
        stamp,
        r["due"],
        reason,
        lots,
        mult,
        r["entry"],
        price,
        r["initialStop"],
        r["initialTarget"],
        r["stop"],
        r["target"],
        loss,
        notional,
        amounts["gross"],
        amounts["fees"],
        amounts["slippage"],
        amounts["net"],
        amounts["stressFee"],
        amounts["stressSlip"],
        amounts["stress"],
        adverse,
        amounts["worst"],
        cash,
        peak,
        equity,
        round(peak - low, 6),
        dd_pct,
        streak,
        int(bool(until)),
        until,
        int(halted),
        r["efficiency"],
        r["volatility"],
        r["volumeRatio"],
    ]


def verify_stats(rows, stats, filtered, skipped):
    check(risk.metrics(rows, filtered, skipped) == stats, "summary differs from trace")
    longest = max(
        (
            sum(1 for _ in g)
            for negative, g in groupby(rows, key=lambda r: r["net"] < 0)
            if negative
        ),
        default=0,
    )
    check(stats["maxLossStreak"] == longest, "uncensored loss streak")
    check(
        stats["accountDdPct"] == max((r["ddPct"] for r in rows), default=0),
        "account drawdown",
    )


def verify_window(trial, side, fold, days, history, rule, account, rows, stats):
    """Enumerate eligible signals anew, including blocked and zero-lot entries."""
    symbol, fees, mult = trial["symbol"], trial["fees"], trial["multiplier"]
    base = risk.RULES[rule][0]
    exported = []
    filtered = skipped = 0
    next_free = ""
    for day in days:
        bars = history[day]
        for seg in (bars[:120], bars[120:]):
            for i in range(60, 106, 5):
                stamp = seg[i - 1]["time"]
                if stamp < next_free or not seg[i]["volume"]:
                    continue
                f = risk.features(seg[:i])
                kind = resonance.decision(f, side, base)
                if not kind:
                    continue
                if not risk.allowed(f, rule):
                    filtered += 1
                    continue
                p = resonance.position(f, side, base, seg[i]["open"], kind)
                lots, loss, notional = lots_for(account, p, fees, mult)
                if lots == 0:
                    skipped += 1
                    continue
                check(
                    len(exported) < len(rows), f"{symbol} {side} {stamp} missing trade"
                )
                r = rows[len(exported)]
                check(
                    r["time"] == stamp and r["rule"] == rule,
                    f"{symbol} {side} {stamp} entry mismatch",
                )
                check(
                    not account["halted"] and day > account["blockedUntil"],
                    "opened during halt",
                )
                check(
                    all(
                        r[k] == f[k]
                        for k in ("efficiency", "volatility", "volumeRatio")
                    ),
                    "entry feature",
                )
                values = settle(account, r, p, seg, i, fees, mult, lots, loss, notional)
                next_free = r["exitTime"]
                exported.append(
                    [
                        symbol,
                        trial["contracts"][day],
                        "多" if side == "long" else "空",
                        "滚动" if fold else "留出",
                        fold,
                        *values,
                    ]
                )
    check(len(exported) == len(rows), f"{symbol} {side} {fold} unauthorized trade")
    verify_stats(rows, stats, filtered, skipped)
    return exported


def compact(trial):
    result = {k: v for k, v in trial.items() if k not in (*risk.SIDES, "contracts")}
    contracts = trial["contracts"]
    result["contractsHash"] = svc._digest(contracts)
    result["contractPeriods"] = []
    for code, group in groupby(sorted(contracts), key=contracts.get):
        dates = list(group)
        result["contractPeriods"].append(
            {"contract": code, "start": dates[0], "end": dates[-1]}
        )
    for side in risk.SIDES:
        result[side] = {
            k: v
            for k, v in trial[side].items()
            if k not in ("scores", "trades", "tracking")
        }
    return result


def reconstruct(db, symbol):
    reference = read(db, "sentinel_review", symbol)
    state = read(db, "risk_state", symbol)
    check(
        not state.get("error") and not reference.get("error"), f"{symbol} stale archive"
    )
    report = reference["latest"]
    trial = read(db, svc._area(symbol, risk), state["id"])
    fees = svc.pricing()
    check(
        state["id"]
        == state["target"]
        == trial["id"]
        == svc._target(report, fees, risk),
        "trial identity",
    )
    dates = risk.dates(report["through"])
    days, pair_days = dates[:-2], dates[-2:]
    check(pair_days == report["dates"], "holdout boundary")
    query = (
        "SELECT value FROM records WHERE area=? AND key BETWEEN ? AND ? ORDER BY key"
    )
    history = [
        json.loads(r[0])
        for r in db.execute(query, ("learning_minutes/" + symbol, days[0], days[-1]))
    ]
    check(
        [d["day"] for d in history] == days, f"{symbol} incomplete development history"
    )
    train_id = svc._digest([symbol, risk.VERSION, fees, history])
    check(trial["trainId"] == train_id, "development input hash")
    frozen = read(db, "risk_frozen", train_id)
    check(
        frozen["trainId"] == train_id and frozen["locked"] == trial["locked"],
        "freeze metadata",
    )
    contracts = {d["day"]: d["contract"] for d in history + report["validation"]}
    check(
        contracts == trial["contracts"]
        and all(
            cffex.MONTH.fullmatch(k) and k[:2] == symbol[:2] for k in contracts.values()
        ),
        "month mapping",
    )
    by_day = {d["day"]: d["bars"] for d in history}
    trace = []
    model = risk.walk(
        [b for day in history for b in day["bars"]], days, fees, symbol, trace=trace
    )
    check(
        all(frozen[k] == v for k, v in model.items()), "frozen selection or statistics"
    )
    check(len(trace) == 2 * risk.FOLDS == 16, "missing trace")
    by_fold = {(side, fold): rows for side, fold, rows in trace}
    exported = []
    bounds = [risk.TRAIN + i * (len(days) - risk.TRAIN) // 8 for i in range(9)]
    for side in risk.SIDES:
        policy = frozen[side]
        check(len(policy["folds"]) == 8, "fold count")
        account = risk.book()
        rolling = []
        filtered = skipped = 0
        for i, (start, end) in enumerate(pairwise(bounds), 1):
            fold = policy["folds"][i - 1]
            check(
                [fold[k] for k in ("trainStart", "trainEnd", "start", "end")]
                == [
                    days[start - risk.TRAIN],
                    days[start - 1],
                    days[start],
                    days[end - 1],
                ],
                "rolling window boundary",
            )
            rows = by_fold[side, i]
            exported.extend(
                verify_window(
                    trial,
                    side,
                    i,
                    days[start:end],
                    by_day,
                    fold["rule"],
                    account,
                    rows,
                    fold["stats"],
                )
            )
            rolling.extend(rows)
            filtered += fold["stats"]["filtered"]
            skipped += fold["stats"]["skipped"]
        verify_stats(rolling, policy["roll"], filtered, skipped)
        check(account == policy["closingBook"], f"{symbol} {side} closing book")

    # Open the test pair only after all frozen policies and rolling ledgers match.
    pair = read(db, "learning_input", symbol)
    check(
        pair["digest"] == trial["pairHash"] == svc._digest(pair["bars"]), "holdout hash"
    )
    check(pair["id"] == report["id"] == trial["report_id"], "holdout identity")
    learning_data.verify_pair(report, pair["bars"], datetime.now(svc.ZONE))
    fresh = risk.validate(frozen, pair["bars"], pair_days)
    for k, v in fresh.items():
        if k in risk.SIDES:
            check(
                all(trial[k][name] == value for name, value in v.items()),
                "test side mismatch",
            )
        else:
            check(trial[k] == v, f"test metadata {k}")
    by_day.update(
        {d: pair["bars"][i * 240 : (i + 1) * 240] for i, d in enumerate(pair_days)}
    )
    keys = {s: [frozen[s]["rule"]] for s in risk.SIDES}
    paths = risk.tapes(pair["bars"], pair_days, fees, trial["multiplier"], keys)
    summary = compact(trial)
    for side in risk.SIDES:
        policy = trial[side]
        standalone = risk.book()
        exported.extend(
            verify_window(
                trial,
                side,
                0,
                pair_days,
                by_day,
                policy["rule"],
                standalone,
                policy["trades"],
                policy["test"],
            )
        )
        carry = policy["closingBook"].copy()
        continued = carry.copy()
        carried, stats = risk.replay(paths[side][policy["rule"]], pair_days, continued)
        check(stats == policy["carry"], "continuation metrics")
        verify_window(
            trial, side, 0, pair_days, by_day, policy["rule"], carry, carried, stats
        )
        check(carry == continued, "continuation account")
        summary[side].update(testClosingBook=standalone, carryClosingBook=carry)
    return exported, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()
    targets = [p.resolve() for p in (args.csv, args.summary) if p]
    if len(set(targets)) != len(targets) or any(p.exists() for p in targets):
        parser.error("export paths must be distinct and new")
    rows = []
    summaries = {}
    db = sqlite3.connect(store.DB.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        db.execute("BEGIN")
        for symbol in learning_data.SYMBOLS:
            entries, model = reconstruct(db, symbol)
            rows.extend(entries)
            summaries[symbol] = model
            for side in risk.SIDES:
                policy = model[side]
                print(
                    symbol,
                    side,
                    "rolling",
                    policy["roll"]["samples"],
                    policy["roll"]["net"],
                    "holdout",
                    policy["test"]["samples"],
                    policy["test"]["net"],
                    "passed",
                    policy["passed"],
                    flush=True,
                )
    finally:
        db.close()
    check(all(len(r) == len(HEADER) for r in rows), "CSV columns")
    check(len(rows) == len({(r[0], r[2], r[7]) for r in rows}), "duplicate fill")
    if args.csv:
        with args.csv.open("x", encoding="utf-8-sig", newline="") as output:
            writer = csv.writer(output)
            writer.writerow(HEADER)
            writer.writerows(sorted(rows, key=lambda r: (r[7], r[0], r[2])))
    if args.summary:
        with args.summary.open("x", encoding="utf-8") as output:
            json.dump(summaries, output, ensure_ascii=False, allow_nan=False, indent=2)
            output.write("\n")


if __name__ == "__main__":
    main()
