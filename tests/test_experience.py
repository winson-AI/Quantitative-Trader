import pytest

from quant.experience import interpret_experience
from quant.strategies import PARAMS


@pytest.mark.parametrize(
    "strategy,text,expected",
    [
        (
            "trend",
            "亏损5%止损，盈利12%止盈，最多持有20天",
            {"stop_loss": 5, "take_profit": 12, "max_hold": 20},
        ),
        (
            "reversion",
            "止损5%，止盈12%，持仓上限10天",
            {"stop_loss": 5, "take_profit": 12, "max_hold": 10},
        ),
        (
            "trend",
            "短均线10日，长均线60日，年化波动率上限35%",
            {"fast_days": 10, "slow_days": 60, "vol_cap": 35},
        ),
        (
            "breakout",
            "突破30日新高，跌破10日低点退出",
            {"entry_days": 30, "exit_days": 10},
        ),
        (
            "reversion",
            "布林带周期20日，标准差倍数2.5",
            {"period": 20, "deviations": 2.5},
        ),
        (
            "trend",
            "快线：10，慢线=60、波动率不超过 30.5 %；最长持仓 15 个交易日。",
            {"fast_days": 10, "slow_days": 60, "vol_cap": 30.5, "max_hold": 15},
        ),
        (
            "breakout",
            "收盘突破过去 30 个交易日最高价时入场\n跌破前10天最低价平仓; 持有满12天后卖出",
            {"entry_days": 30, "exit_days": 10, "max_hold": 12},
        ),
        (
            "reversion",
            "２０日布林线，２．５倍标准差。浮亏达到３．２５％就止损，获利10%时止盈",
            {"period": 20, "deviations": 2.5, "stop_loss": 3.25, "take_profit": 10},
        ),
        (
            "trend",
            "10日短均线,60日长均线。持有时间不超过30日",
            {"fast_days": 10, "slow_days": 60, "max_hold": 30},
        ),
    ],
)
def test_explicit_parameters_and_aliases(strategy, text, expected):
    result = interpret_experience(text, strategy)
    assert result["params"] == expected
    assert not result["unmatched"]
    assert len(result["recognized"]) == len(expected)


def test_conflicting_values_suppress_only_that_parameter():
    result = interpret_experience("止损5%，亏损 8% 止损，止盈12%，盈利12%止盈", "trend")
    assert result == {
        "params": {"take_profit": 12},
        "recognized": ["止盈 12%"],
        "unmatched": ["止损5%", "亏损 8% 止损"],
    }


def test_retraction_keeps_both_clauses_visible():
    result = interpret_experience("止损5%，不要止损，止盈12%", "breakout")
    assert result["params"] == {"take_profit": 12}
    assert result["unmatched"] == ["止损5%", "不要止损"]


@pytest.mark.parametrize("strategy", list(PARAMS))
def test_ui_labels_are_valid_rule_names(strategy):
    fields = PARAMS[strategy]
    source = "，".join(
        f"{spec['label']} {spec['default']}{spec['unit']}" for spec in fields.values()
    )
    result = interpret_experience(source, strategy)
    assert not result["unmatched"]
    assert result["params"] == {key: spec["default"] for key, spec in fields.items()}


def test_whitespace_can_separate_complete_rules_only():
    result = interpret_experience("跌了5%就止损 涨了12%就止盈 最长持仓20天", "trend")
    assert result["params"] == {"stop_loss": 5, "take_profit": 12, "max_hold": 20}
    assert not result["unmatched"]


@pytest.mark.parametrize(
    "note",
    [
        "不要止损5%",
        "止盈10%或20%",
        "不要在亏损5%时止损",
        "亏损5%止损但熊市例外",
        "止损 5 8%",
        "1,000%止盈",
        "不要 止损5%",
        "止损5% 或 8%",
        "止损-5%",
        "止损5",
        "止盈0.1",
        "最多持有10.5天",
        "年化波动率下限30%",
        "止损1e309%",
        "止损" + "9" * 5000 + "%",
        "手续费5个基点",
        "eval('止损5%')",
        "突破30日新高",
    ],
)
def test_unsupported_ambiguous_or_other_strategy_kept_verbatim(note):
    result = interpret_experience(f"{note}；短均线10日", "trend")
    assert result["params"] == {"fast_days": 10}
    assert result["unmatched"] == [note]


def test_no_defaults_or_bounds_inference():
    assert interpret_experience(" ，。\n", "reversion") == {
        "params": {},
        "recognized": [],
        "unmatched": [],
    }
    # Validation belongs to normalize_params, not the text parser.
    result = interpret_experience("短均线90日，长均线20日，止损0%", "trend")
    assert result["params"] == {"fast_days": 90, "slow_days": 20, "stop_loss": 0}
