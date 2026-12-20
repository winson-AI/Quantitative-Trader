"""Reproduce frozen day/night controls from one read-only SQLite snapshot.

Run python -m tests.swing_controls to check the published files or pass
--write to regenerate only the CSV and Markdown. No training or network calls.
"""

import argparse
import csv
import io
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from math import fsum, isclose
from pathlib import Path

from quant import learning_data, risk, store, swing, swing_cost, swing_data
from quant.sentinel_learning import _digest

DATE = "2026-12-18"
NOW = datetime.fromisoformat(DATE + "T15:01:00+08:00")
BASE = Path(__file__).resolve().parents[1] / "validation" / f"swing-controls-{DATE}"
FAMILIES = {"day": "日内", "night": "隔夜"}
SIZES = {"fixed": "固定", "dynamic": "动态"}


def check(ok, what):
    if not ok:
        raise ValueError(what)


def read(db, area, key):
    row = db.execute(
        "SELECT value FROM records WHERE area=? AND key=?", (area, key)
    ).fetchone()
    check(row, f"缺少归档 {area}/{key}")
    return json.loads(row[0])


def inputs(db, symbol, days, *, pair=None, prior=()):
    """Equivalent to swing_data.load using verified archives only."""
    recent = [d["contract"] for d in prior]
    history = []
    for i, day in enumerate(days):
        if pair is None:
            main = read(db, "learning_minutes/" + symbol, day)
            check(main["day"] == day, day)
            code, bars = main["contract"], main["bars"]
        else:
            code, bars = pair[i]
        expiry = swing_data.expiry(code)
        check(code[:2] == symbol[:2] and day <= expiry, code)
        daily = read(db, "learning_exchange", day)
        previous = {}
        for old in dict.fromkeys(recent):
            if old != code and day <= swing_data.expiry(old):
                cached = read(db, "swing_minutes/" + old, day)
                check(
                    cached["daily"] == daily[old] and cached["minuteSource"] == "天勤",
                    old,
                )
                previous[old] = cached["bars"]
        for name, tape in [(code, bars), *previous.items()]:
            ref = daily[name]
            check(ref["date"] == day and ref["contract"] == name, name)
            check(learning_data._verify(tape, day, NOW, ref) == tape, day)
        history.append(
            {
                "day": day,
                "contract": code,
                "bars": bars,
                "expiry": expiry,
                "previous": previous,
            }
        )
        recent = [*recent[-1:], code]
    return history


def locked_choices(model):
    """Tie order is model order, independent of serialized JSON key order."""
    scores = model["scores"]
    choices = {}
    for family in FAMILIES:
        eligible = [k for k in swing.RULES if k in scores and swing.family(k) == family]
        choices[family] = max(eligible, key=scores.__getitem__)
    check(
        max(choices.values(), key=scores.__getitem__) == model["rule"], "冻结候选不符"
    )
    return choices


def rolling(frozen, history):
    keys = {
        s: {
            fold["choices"][family]
            for fold in frozen[s]["folds"]
            for family in FAMILIES
        }
        for s in swing.SIDES
    }
    paths = swing.tapes(history, frozen["fees"], frozen["multiplier"], keys)
    combined = {}
    for side in swing.SIDES:
        model = frozen[side]
        check(len(model["folds"]) == swing.FOLDS, "滚动轮次不完整")
        for family in FAMILIES:
            combined[side, family] = rows = []
            for fold in model["folds"]:
                name = fold["choices"][family]
                check(swing.family(name) == family, "滚动策略族错误")
                trades = swing.window(paths[side][name], [fold["start"], fold["end"]])
                check(swing.pair(trades) == fold[family], f"{name} 单轮不符")
                rows.extend(trades)
            check(swing.pair(rows) == model[family], family + " 滚动不符")
    return combined


def holdout(db, frozen, trial, history, days, choices):
    symbol = frozen["symbol"]
    state = read(db, "sentinel_review", symbol)
    report = state["latest"]
    saved = read(db, "learning_input", symbol)
    bars = saved["bars"]
    check(
        not state["error"]
        and report["dates"] == days == trial["testDates"]
        and report["id"] == saved["id"] == trial["report_id"]
        and _digest(bars) == saved["digest"] == trial["pairHash"],
        "双日输入校验失败",
    )
    learning_data.verify_pair(report, bars, NOW)
    pairs = [
        (v["contract"], bars[240 * i : 240 * (i + 1)])
        for i, v in enumerate(report["validation"])
    ]
    tape = inputs(db, symbol, days, pair=pairs, prior=history[-2:])
    check(_digest(tape) == trial["holdoutHash"], "换月留出数据不符")
    paths = swing.tapes(
        tape,
        frozen["fees"],
        frozen["multiplier"],
        {s: list(choices[s].values()) for s in swing.SIDES},
        prior=frozen["priorMonth"],
    )
    for side in swing.SIDES:
        model = frozen[side]
        rows = paths[side][model["rule"]]
        check(swing.pair(rows) == trial[side]["test"], "已选留出指标不符")
        if model["sizing"] == "dynamic":
            rows = [swing.scale(r, r["dynamicLots"]) for r in rows]
        check(rows == trial[side]["trades"], "已选留出成交不符")
    return paths


def attribution(rows, fees):
    """Fixed lot, unchanged prices. Reprice actual next-session exits as day closes."""
    night, early = [], []
    for r in rows:
        held = r["time"][:10] != r["exitTime"][:10]
        check(held == r["overnight"] and r["lots"] == 1, "手数或跨日标记错误")
        (night if held else early).append(r)
    alternate = [
        swing_cost.fill(r["side"], r["entry"], r["exit"], False, fees, r["multiplier"])
        for r in night
    ]
    held_net = fsum(r["net"] for r in night)
    early_net = fsum(r["net"] for r in early)
    all_day = fsum(r["net"] for r in alternate) + early_net
    saved = fsum(r["closeFee"] for r in alternate) - fsum(r["closeFee"] for r in night)
    check(isclose(held_net + early_net, all_day + saved, abs_tol=1e-5), "费率归因不平")
    return {
        "实际过夜笔数": len(night),
        "实际过夜净元": round(held_net, 8),
        "当日早退笔数": len(early),
        "当日早退净元": round(early_net, 8),
        "全按平今净元": round(all_day, 8),
        "平昨节费元": round(saved, 8),
    }


def summary(frozen, side, family, rule, rolls, tests):
    model = frozen[side]
    folds = model["folds"]
    record = {
        "品种": frozen["symbol"],
        "方向": "多" if side == "long" else "空",
        "策略族": FAMILIES[family],
        "留出前冻结候选": rule,
        "训练评分": model["scores"][rule],
        "原模型选中": "是" if rule == model["rule"] else "否",
        "滚动开始": folds[0]["start"],
        "滚动结束": folds[-1]["end"],
        "滚动轮数": len(folds),
        "留出状态": "有成交" if tests else "无样本",
    }
    for label, trades in (("滚动", rolls), ("留出", tests)):
        record[label + "笔数"] = len(trades)
        stats = swing.pair(trades)
        for size, name in SIZES.items():
            prefix = label + name
            for field, unit in [
                ("lots", "手数"),
                ("gross", "毛元"),
                ("fees", "手续费元"),
                ("slippage", "滑点元"),
                ("net", "净元"),
                ("stress", "压力净元"),
                ("drawdown", "最大回撤元"),
                ("ddPct", "最大回撤百分比"),
            ]:
                record[prefix + unit] = stats[size][field] if trades else None
            if label == "滚动":
                stats_by_fold = [f[family][size] for f in folds]
                record[prefix + "压力盈利轮数"] = sum(
                    f["samples"] >= 10 and f["stress"] > 0 for f in stats_by_fold
                )
        for k, v in attribution(trades, frozen["fees"]).items():
            record[label + "固定" + k] = v if trades and family == "night" else None
    for day in risk.dates(DATE)[-2:]:
        realized = [t for t in tests if t["exitTime"][:10] == day]
        record[day + "平仓笔数"] = len(realized)
        for size, name in SIZES.items():
            record[day + name + "净元"] = (
                swing.pair(realized)[size]["net"] if realized else None
            )
    return record


def report(db, symbol):
    state = read(db, "swing_state", symbol)
    trial = read(db, "swing_trials/" + symbol, state["id"])
    frozen = read(db, "swing_frozen", trial["trainId"])
    check(
        trial["through"] == DATE
        and frozen["symbol"] == symbol
        and frozen["version"] == swing.VERSION
        and trial["fees"] == frozen["fees"]
        and frozen["capital"] == 5_000_000
        and frozen["fees"] == swing_cost.DEFAULT
        and not state["error"],
        "冻结模型版本或区间不符",
    )
    choices = {s: locked_choices(frozen[s]) for s in swing.SIDES}
    dates = risk.dates(DATE)
    history = inputs(db, symbol, dates[:-2])
    check(
        _digest([symbol, swing.VERSION, frozen["fees"], history])
        == frozen["trainId"]
        == trial["trainId"],
        "开发数据不符",
    )
    rolls = rolling(frozen, history)
    tests = holdout(db, frozen, trial, history, dates[-2:], choices)
    return [
        summary(frozen, s, f, key, rolls[s, f], tests[s][key])
        for s in swing.SIDES
        for f, key in choices[s].items()
    ]


def markdown(rows):
    night = [r for r in rows if r["策略族"] == "隔夜"]
    day = [r for r in rows if r["策略族"] == "日内"]
    positive = [r for r in night if r["滚动固定净元"] > 0]
    remain = sum(r["滚动固定全按平今净元"] > 0 for r in positive)
    missing = sum(r["留出笔数"] == 0 for r in rows)
    fees = swing_cost.DEFAULT
    lines = [
        f"# 日内与隔夜对照 · {DATE}",
        "",
        (
            f"固定一手滚动净盈利的方向，日内有 {sum(r['滚动固定净元'] > 0 for r in day)}/8，"
            f"隔夜有 {len(positive)}/8。对后者仅改用平今费率，仍有 {remain} 个方向为正。"
            f"隔夜改用动态仓位后有 {sum(r['滚动动态净元'] > 0 for r in night)}/8 净盈利。"
        ),
        "",
        (
            f"**这项事后对照仅用于解释收益。** 两日留出的 16 组中有 {missing} 组无成交。"
            "不得按留出结果重新挑选策略，不用于上线、调整未来参数或推断盈利能力。"
        ),
        "",
        "## 滚动回放与最后两天",
        "",
        (
            f"滚动区间为 {rows[0]['滚动开始']} 至 {rows[0]['滚动结束']}。每轮沿用训练时选出的各族规则，"
            "剔除计划退出跨越窗口的交易。12 月 17、18 日留出只回放此前各族冻结评分最高的规则，"
            "同分按 RULES 定义顺序。表内星号标注原模型已选策略族，8 个原选方向的留出成交和指标均与归档一致。"
        ),
        "",
        (
            "滚动列依次列出净额、压力净额、最大回撤率和压力盈利轮数（共 8 轮，每轮须至少 10 笔）。"
            "留出列依次列出净额和压力净额。金额为人民币元，四舍五入到元。每个方向以 500 万元单独模拟，"
            "动态仓位为 1 至 2 手。无样本的金额留空，CSV 另列各日已平仓损益。"
        ),
        "",
        "| 品种方向 | 策略族 | 滚动笔数 | 固定滚动 | 动态滚动 | 留出笔数 | 固定留出 | 动态留出 |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        cells = [
            row["品种"] + row["方向"],
            row["策略族"] + ("★" if row["原模型选中"] == "是" else ""),
            str(row["滚动笔数"]),
        ]
        for size in SIZES.values():
            p = "滚动" + size
            cells.append(
                f"{row[p + '净元']:,.0f} / {row[p + '压力净元']:,.0f} / "
                f"{row[p + '最大回撤百分比']:.2f}% / {row[p + '压力盈利轮数']}"
            )
        cells.append(str(row["留出笔数"] or "无样本"))
        for size in SIZES.values():
            p = "留出" + size
            cells.append(
                f"{row[p + '净元']:,.0f} / {row[p + '压力净元']:,.0f}"
                if row["留出笔数"]
                else ""
            )
        lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "",
        "## 隔夜策略的收益归因",
        "",
        (
            "按实际退出日期拆分固定一手的整笔模拟净额。跨日交易包含入场日及退出日的盘中损益，"
            "不等于单纯的隔夜跳空收益。当天早退计入平今费用。两列净额之和等于该方向的隔夜策略净额。"
        ),
        "",
        (
            f"开仓、平昨、平今费率分别为成交金额的万分之 {fees['open']}、{fees['overnight']}、{fees['close']}。"
            f"每边滑点 {fees['slip']} 跳，每跳 {fees['tick']} 点，压力场景每边再加 1 跳。"
            "反事实只把实际跨日平仓改按平今费率计费，价格、时点、滑点与手数保持原样。节费已计入实际净额。"
        ),
        "",
        "下表为滚动窗口合计，金额单位为元。",
        "",
        "| 品种方向 | 跨日笔数 | 跨日净额 | 早退笔数 | 早退净额 | 平昨节费 | 全按平今净额 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in night:
        cells = [row["品种"] + row["方向"]]
        for key in (
            "实际过夜笔数",
            "实际过夜净元",
            "当日早退笔数",
            "当日早退净元",
            "平昨节费元",
            "全按平今净元",
        ):
            cells.append(f"{row['滚动固定' + key]:,.0f}")
        lines.append("| " + " | ".join(cells) + " |")
    lines += ["", "两日留出中，隔夜策略有成交的方向如下。", ""]
    for row in night:
        if row["留出笔数"]:
            kind = "跨日" if row["留出固定实际过夜笔数"] else "当天早退"
            lines.append(
                f"- {row['品种']}{row['方向']} {kind}，固定一手净额 {row['留出固定净元']:,.2f} 元，"
                f"平昨节费 {row['留出固定平昨节费元']:,.2f} 元，全按平今计费后净额 {row['留出固定全按平今净元']:,.2f} 元。"
            )
    lines.extend(
        [
            "",
            (
                f"[查看完整数据和各族冻结候选]({BASE.name}.csv)。"
                "在项目根目录用 `.venv/bin/python -m tests.swing_controls` 只读复核。"
            ),
        ]
    )
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write", action="store_true", help="regenerate the two validation files"
    )
    args = parser.parse_args()
    with closing(
        sqlite3.connect(store.DB.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        rows = [row for symbol in learning_data.SYMBOLS for row in report(db, symbol)]
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    for suffix, content in (
        (".csv", "\ufeff" + out.getvalue()),
        (".md", markdown(rows)),
    ):
        path = BASE.with_suffix(suffix)
        if args.write:
            path.write_bytes(content.encode("utf-8"))
        check(path.read_bytes() == content.encode("utf-8"), f"结果与 {path.name} 不符")
    print(f"已复核 {len(rows)} 个策略对照，数据库只读")


if __name__ == "__main__":
    main()
