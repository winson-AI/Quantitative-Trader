"""Exercise a matrix of real network regressions without changing any personal settings."""

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zoneinfo import ZoneInfo

from quant import store
from quant.catalog import STARTERS
from quant.strategies import STRATEGIES
from quant.tuning import Submission, validate

SAMPLES = {
    "trend": "短均线10日，长均线60日，年化波动率上限35%",
    "breakout": "突破30日新高，跌破15日低点退出",
    "reversion": "布林带周期15日，标准差倍数2.5",
}


def verify():
    start = datetime.now(ZoneInfo("Asia/Shanghai"))
    print(
        f"# 策略微调联网验收\n\n北京时间 {start:%Y-%m-%d %H:%M:%S} 开始。每次提交都重新联网取数，使用隔离数据库，未应用任何配置。\n"
    )
    for key, example in SAMPLES.items():
        print(f"- {STRATEGIES[key]['name']}采用示例经验“{example}”。")
    print(
        "\n下表为同批最新日线、单边成本 10 个基点下的最近 60 个交易日累计收益。示例用于检验参数能否正确生效，不构成投资建议。零成交可能导致区间收益为零。\n"
    )
    print("| 标的 | 策略 | 数据截止日 | 来源 | 复核 | 原规则 | 微调后 | 成交次数变化 |")
    print("|---|---|---|---|---|---:|---:|---:|")
    for asset in STARTERS:
        for key, example in SAMPLES.items():
            run = validate(
                Submission(symbol=asset["symbol"], strategy=key, experience=example)
            )
            meta = run["market_data"]
            a, b = run["before"]["recent"], run["after"]["recent"]
            assert a["end"] == b["end"] == meta["date"] and a["start"] == b["start"]
            assert a["benchmark_pct"] == b["benchmark_pct"] and run["recent_days"] == 60
            assert run["params"] != run["original"]
            print(
                f"| {asset['symbol']} | {STRATEGIES[key]['name']} | {meta['date']} | [{meta['source']}]({meta['url']}) | {meta['verification']} | {a['return_pct']:+.2f}% | {b['return_pct']:+.2f}% | {a['trades']} → {b['trades']} |"
            )
    assert not store.items("rules")
    print(
        f"\n共 {len(STARTERS) * len(SAMPLES)} 次联网回归，所有原规则与候选版本的对照区间、买入持有基准均一致。无个人规则被启用。"
    )


if __name__ == "__main__":
    with TemporaryDirectory() as tmp, patch.object(store, "DB", Path(tmp) / "test.db"):
        store.init()
        verify()
