"""python -m tests.verify_live > validation/report.md

Exercise each T-5 schedule on live completed bars. Only the tick time supplied
to schedule() moves. Do not write simulated reports to the application DB.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
from zoneinfo import ZoneInfo

from quant import desk, store
from quant.catalog import CATALOG, INDICES, MARKETS
from quant.sessions import market_clock
from quant.strategies import STRATEGIES


def verify():
    now = datetime.now(UTC)
    bj = ZoneInfo("Asia/Shanghai")
    entries, indices, durations = [], [], []
    print("# QuantFlow 联网验证与盘前演练\n")
    print(
        f"验证于北京时间 {now.astimezone(bj):%Y-%m-%d %H:%M:%S}。价格来自线上行情接口。"
        "每个市场使用独立临时库，模拟时钟走到下一交易日开盘前五分钟。仅适合在常规盘外运行。"
        "以下耗时是本次演练结果，实际盘前执行仍受服务状态和网络影响。\n"
    )
    for market in MARKETS:
        clock = market_clock(market, now)
        when = datetime.fromisoformat(clock["next_prepare"])
        if market_clock(market, when)["last_close_date"] != clock["last_close_date"]:
            raise RuntimeError("请在收盘后测试，确保下次盘前所需的日线已完整")
        assets = [a for a in CATALOG if a["market"] == market]
        with (
            TemporaryDirectory() as tmp,
            patch.object(store, "DB", Path(tmp) / "test.db"),
            patch.object(store, "STARTERS", assets),
            patch.object(desk, "MARKETS", (market,)),
        ):
            store.init()
            store.write("attempt", market, when.timestamp() - 2)
            desk.schedule(when - timedelta(seconds=1))
            assert not store.items("reports")
            start = perf_counter()
            desk.schedule(when)
            elapsed = perf_counter() - start
            snapshot = store.items("reports")
            assert len(snapshot) == 1
            report = next(iter(snapshot.values()))
            assert report["mode"] == "preopen"
            assert len(report["entries"]) == len(assets)
            desk.schedule(when + timedelta(seconds=5))
            assert store.items("reports") == snapshot
            entries.extend(report["entries"])
            indices.extend(
                desk.quote(a, when) for a in INDICES if a["market"] == market
            )
            durations.append((market, when, len(assets), elapsed, report["through"]))
    print("## 调度结果\n")
    print("| 市场 | 模拟准备时间（北京） | 行情截止日 | 自选数 | 耗时 |")
    print("|---|---|---|---:|---:|")
    for m, t, n, elapsed, d in durations:
        print(
            f"| {m} | {t.astimezone(bj):%Y-%m-%d %H:%M} | {d} | {n} | {elapsed:.2f} 秒 |"
        )
    print(
        "\n各市场在准备前 1 秒没有生成简报。到点归档一次，5 秒后再次检查时归档未被重复写入。\n"
    )
    all_quotes = entries + indices
    good = [q for q in all_quotes if not q["issue"]]
    independent = [
        q
        for q in good
        if "同源" not in q["verification"] and "已与" in q["verification"]
    ]
    same = [q for q in good if "同源" in q["verification"]]
    count = sum(len(q["analyses"]) for q in entries)
    print(
        f"## 数据校验\n\n共 {len(all_quotes)} 个标的及指数，{len(good)} 个通过。"
        f"其中 {len(independent)} 个跨平台核价，{len(same)} 个同平台报价复核，"
        f"{len(good) - len(independent) - len(same)} 个仅做单源校验。复核针对最近一个收盘价。\n"
    )
    print("| 标的 | 代码 | 日线数 | 日期 | 行情来源 | 核验 |")
    print("|---|---|---:|---|---|---|")
    for q in all_quotes:
        print(
            f"| {q['name']} | {q['symbol']} | {q['count']} | {q['date']} | [{q['source']}]({q['url']}) | {q['issue'] or q['verification']} |"
        )
    print(
        f"\n## 策略与模型检验\n\n完成 {count} 次回测。使用全部可用日线，预热 80 日，信号次日开盘或下次净值发布时模拟执行，"
        "单边成本 10 个基点。持有基准不计费用。连续期货不模拟杠杆、保证金、换月，基金不模拟实际申赎限制。"
        "表中回测列为区间累计收益，最后一列为最近 60 个留出样本的方向准确率和训练集多数类基准。"
        "自选样本有选择偏差，历史模拟不保证未来表现。\n"
    )
    accepted = [q for q in entries if not q["issue"]]
    results_by_rule = []
    for key, rule in STRATEGIES.items():
        tests = [q["analyses"][key]["backtest"] for q in accepted]
        wins = sum(b["return_pct"] > b["benchmark_pct"] for b in tests)
        results_by_rule.append(f"{rule['name']} {wins}/{len(tests)}")
    models = [q["model"] for q in accepted if q["model"]]
    improved = sum(m["accuracy"] > m["baseline"] for m in models)
    print(
        "累计收益超过买入持有的标的占比为" + "、".join(results_by_rule) + "。"
        f"方向准确率高于多数类基准的标的有 {improved}/{len(models)}。"
        "计数只用于描述本次预设样本，未作显著性检验。\n"
    )
    print(
        "| 代码 | 买入持有 | "
        + " | ".join(s["name"] for s in STRATEGIES.values())
        + " | 模型 / 基准 |"
    )
    print("|---|---:|---:|---:|---:|---:|")
    for q in entries:
        if q["issue"]:
            continue
        assert set(q["analyses"]) == set(STRATEGIES)
        results = [q["analyses"][s]["backtest"] for s in STRATEGIES]
        assert all(
            b["end"] == q["date"] and b["drawdown_pct"] <= 0 and "equity" not in b
            for b in results
        )
        values = [results[0]["benchmark_pct"]] + [b["return_pct"] for b in results]
        model = q["model"]
        stats = (
            f"{model['accuracy']:.1f}% / {model['baseline']:.1f}%"
            if model
            else "样本不足"
        )
        print(
            f"| {q['symbol']} | "
            + " | ".join(f"{v:+.2f}%" for v in values)
            + f" | {stats} |"
        )
    if len(good) != len(all_quotes):
        raise RuntimeError("部分行情未通过，请检查报告")


if __name__ == "__main__":
    verify()
