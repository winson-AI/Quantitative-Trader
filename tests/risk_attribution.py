"""Read-only counterfactuals. Do not retrieve holdout bars or save model state."""

import csv
from pathlib import Path

from quant import im_profile, regime, risk, store, twoday
from quant import regime_service as svc

ARCHIVE = Path(__file__).resolve().parents[1] / "validation"


def summary(rows):
    stats = risk.metrics(rows)
    return {
        k: round(stats[k], 4)
        for k in (
            "samples",
            "gross",
            "fees",
            "slippage",
            "net",
            "stress",
            "drawdown",
            "ddPct",
            "breakers",
            "avgLots",
            "maxLossStreak",
        )
    }


def old_long(*, trace=None):
    """Hold every original IM0 decision and exit fixed. No substitute trades."""
    with (ARCHIVE / "resonance-2026-12-18.csv").open(encoding="utf-8-sig") as source:
        trades = im_profile.read_entries(source)
    days = twoday.sessions("CFFEX", "2026-12-16", 120)
    history = [store.get("learning_minutes/IM0", d) for d in days]
    im_profile.reproduce(history, trades)
    bars = [b for d in history for b in d["bars"]]
    idx = {b["time"]: n for n, b in enumerate(bars)}
    tape = []
    for r in trades:
        start = idx[r["time"]] + 1
        f = risk.features(bars[start - 60 : start])
        # All original trades used the same 2.8/5.0/2.2 ATR, 60m exits.
        key = "trend-2-15-2-60/flow"
        unit = risk._path(bars, start, f, "long", key, r["kind"], regime.DEFAULT, 200)
        assert all(
            unit[k] == r[k]
            for k in (
                "time",
                "exitTime",
                "entry",
                "exit",
                "net",
                "initialStop",
                "initialTarget",
                "stop",
                "target",
                "stress",
            )
        )
        tape.append(dict(unit, filtered=not risk.allowed(f, key)))
    for label, fixed, unscreened in (
        ("原始一手", True, True),
        ("量波过滤一手", True, False),
        ("动态仓位和熔断", False, True),
        ("动态仓位和熔断加量波过滤", False, False),
    ):
        fills, _ = risk.replay(
            tape, days, risk.book(), fixed=fixed, unscreened=unscreened
        )
        if trace is not None and not fixed and not unscreened:
            accepted = {r["time"]: r for r in fills}
            account = risk.book()
            for unit in tape:
                executed = accepted.get(unit["time"])
                decision = "成交"
                if unit["filtered"]:
                    decision = "行情过滤"
                elif risk.blocked(account, unit["time"][:10]):
                    decision = "熔断"
                elif not risk.size(account, unit):
                    decision = "手数不足"
                else:
                    assert (
                        risk.post(account, unit, risk.size(account, unit)) == executed
                    )
                trace.append(
                    {
                        "time": unit["time"],
                        "decision": decision,
                        "riskPerLot": round(unit["riskPerLot"], 6),
                        "fixedNet": round(unit["net"] * 200, 6),
                        "lots": executed["lots"] if executed else 0,
                        "realized": executed["net"] if executed else 0,
                        "equity": account["equity"],
                        "blockedUntil": account["blockedUntil"],
                    }
                )
        yield {
            "symbol": "IM0",
            "side": "long",
            "fold": "原6轮",
            "group": label,
            **summary(fills),
        }


def separate(symbol):
    """Isolate each fold with fresh risk capital for diagnosis only."""
    state = store.get("risk_state", symbol)
    assert not state["error"]
    trial = store.get("risk_trials/" + symbol, state["id"])
    frozen = store.get("risk_frozen", trial["trainId"])
    days = risk.dates(trial["through"])[:-2]
    history = [store.get("learning_minutes/" + symbol, d) for d in days]
    assert (
        svc._digest([symbol, risk.VERSION, frozen["fees"], history]) == trial["trainId"]
    )
    keys = {s: sorted({w["rule"] for w in frozen[s]["folds"]}) for s in risk.SIDES}
    paths = risk.tapes(
        [b for d in history[risk.TRAIN :] for b in d["bars"]],
        days[risk.TRAIN :],
        frozen["fees"],
        frozen["multiplier"],
        keys,
    )
    for side in risk.SIDES:
        account = risk.book()
        for n, w in enumerate(frozen[side]["folds"], 1):
            tape = paths[side][w["rule"]]
            window = [w["start"], w["end"]]
            _, m = risk.replay(tape, window, account)
            assert m == w["stats"]
            for name, fixed, unfiltered in (
                ("独立重置", False, False),
                ("固定一手", True, False),
                ("无过滤一手", True, True),
            ):
                rows, _ = risk.replay(
                    tape, window, risk.book(), fixed=fixed, unscreened=unfiltered
                )
                yield {
                    "symbol": symbol,
                    "side": side,
                    "fold": n,
                    "group": name,
                    **summary(rows),
                }


def write(path, rows):
    with path.open("x", newline="", encoding="utf-8-sig") as dest:
        writer = csv.DictWriter(dest, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    trace = []
    rows = list(old_long(trace=trace))
    for symbol in risk.MULTIPLIERS:
        rows.extend(separate(symbol))
    write(ARCHIVE / "im-sizing-2026-12-18.csv", trace)
    write(ARCHIVE / "risk-controls-2026-12-18.csv", rows)
