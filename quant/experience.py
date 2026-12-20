"""Parse explicit Chinese rules for a preview. No storage, default values or execution."""

import re

# Normalize only familiar full-width characters. Never join separated numbers.
_WIDTH = str.maketrans("０１２３４５６７８９％．：＝", "0123456789%.:=")
_SEPARATOR = re.compile(r"[；;、。\r\n]+|(?<!\d)[，,]|[，,.．](?!\d)")
_SET = r"(?:[:=]|为|用|取|是|设为|设成|设置为|设置在|设在|调整为|改为|调为|采用)?"
_NUM = r"([0-9]{1,15}(?:\.[0-9]{1,15})?)"
_PERCENT = _NUM + "%"
_DAYS = r"([0-9]{1,15})(?:个?交易日|日|天)"
_LOOKBACK = _DAYS + "?"
_HOLD = r"(?:持有|持仓|持股)(?:期|期限|时长|时间|天数)?"
_SHORT = r"(?:短(?:期)?(?:均线|移动平均线)|快(?:均)?线)"
_LONG = r"(?:长(?:期)?(?:均线|移动平均线)|慢(?:均)?线)"
_BOLL = r"(?:布林带|布林线|布林通道|布林|BOLL)"
_WINDOW = r"(?:周期|窗口|天数)?"
_WHEN = r"(?:时|后)?(?:即|就|则)?"


def _threshold(action, movement):
    return (
        rf"(?:单笔|固定)?{action}(?:线|比例|幅度|阈值)?{_SET}{_PERCENT}",
        rf"(?:(?:单笔)?{movement}(?:达到|到|达|了)?)?{_PERCENT}{_WHEN}{action}",
    )


# Each pattern must match a complete fragment, with exactly one numeric capture.
_COMMON = {
    "stop_loss": ("止损", "%", _threshold("止损", "(?:亏损|浮亏|下跌|跌幅|亏|跌)")),
    "take_profit": (
        "止盈",
        "%",
        _threshold("止盈", "(?:盈利|获利|浮盈|上涨|涨幅|赚|涨)"),
    ),
    "max_hold": (
        "最长持有",
        "天",
        (
            rf"(?:最多|最长|最大|至多){_HOLD}{_SET}{_DAYS}",
            rf"{_HOLD}(?:上限|最多|最长|至多|不超过|≤|<=){_SET}{_DAYS}",
            rf"{_HOLD}满{_DAYS}{_WHEN}(?:退出|平仓|卖出)",
            rf"(?:最长|最大)持(?:有|仓)天数{_SET}([0-9]{{1,15}})",
        ),
    ),
}
_STRATEGIES = {
    "trend": {
        "fast_days": (
            "短均线",
            "日",
            (
                rf"{_SHORT}{_WINDOW}{_SET}{_LOOKBACK}",
                rf"{_DAYS}(?:为|作)?{_SHORT}",
            ),
        ),
        "slow_days": (
            "长均线",
            "日",
            (
                rf"{_LONG}{_WINDOW}{_SET}{_LOOKBACK}",
                rf"{_DAYS}(?:为|作)?{_LONG}",
            ),
        ),
        "vol_cap": (
            "年化波动率上限",
            "%",
            (
                rf"(?:年化)?波动率?(?:上限|阈值|不超过|≤|<=){_SET}{_PERCENT}",
                rf"(?:最大|最高)(?:年化)?波动率{_SET}{_PERCENT}",
            ),
        ),
    },
    "breakout": {
        "entry_days": (
            "突破周期",
            "日",
            (
                rf"(?:收盘价?)?(?:突破|上破)(?:此前|过去|前|近)?{_DAYS}(?:新高|高点|最高价?)(?:{_WHEN}(?:买入|开仓|入场))?",
                rf"(?:突破|入场|开仓)(?:周期|窗口|天数){_SET}{_LOOKBACK}",
            ),
        ),
        "exit_days": (
            "跌破退出周期",
            "日",
            (
                rf"(?:收盘价?)?(?:跌破|下破)(?:此前|过去|前|近)?{_DAYS}(?:新低|低点|最低价?)(?:{_WHEN}(?:卖出|平仓|退出|离场))?",
                rf"(?:跌破|退出|离场|平仓)(?:周期|窗口|天数){_SET}{_LOOKBACK}",
            ),
        ),
    },
    "reversion": {
        "period": (
            "布林带周期",
            "日",
            (
                rf"(?:{_BOLL}{_WINDOW}|{_BOLL}?均线周期){_SET}{_LOOKBACK}",
                rf"{_DAYS}{_BOLL}",
            ),
        ),
        "deviations": (
            "标准差倍数",
            "倍",
            (
                rf"{_BOLL}?标准差倍数{_SET}{_NUM}倍?",
                rf"{_BOLL}?标准差{_SET}{_NUM}倍",
                rf"{_BOLL}?{_NUM}倍标准差",
            ),
        ),
    },
}

# A separate veto can contradict an earlier positive rule, e.g. “止损5%，取消止损”.
_VETO = re.compile(r"不(?!超过)|取消|禁用|关闭|避免|放弃|无需|别用|或|还是|否则")
_SUBJECTS = {
    "stop_loss": "止损",
    "take_profit": "止盈",
    "max_hold": _HOLD,
    "fast_days": _SHORT,
    "slow_days": _LONG,
    "vol_cap": "波动",
    "entry_days": "突破|入场|开仓|上破",
    "exit_days": "跌破|退出|平仓|下破",
    "period": _BOLL + "|均线周期",
    "deviations": "标准差",
}


def _proposal(clause, rules):
    if re.search(r"[0-9]\s+[0-9]", clause):
        return None
    clause = re.sub(r"\s+", "", clause)
    for field, (_, _, patterns) in rules.items():
        for pattern in patterns:
            if match := re.fullmatch(pattern, clause):
                literal = match[1]
                if len(literal.replace(".", "").lstrip("0")) > 15:
                    return None
                return field, float(literal) if "." in literal else int(literal)
    return None


def interpret_experience(text: str, strategy: str) -> dict:
    """Return explicit proposals in input order. Conflicts stay in unmatched."""
    rules = _COMMON | _STRATEGIES.get(strategy, {})
    fragments = []
    values = {}
    blocked = set()
    for part in _SEPARATOR.split(text):
        raw = part.strip()
        if not raw:
            continue
        clause = raw.translate(_WIDTH).upper()
        proposal = _proposal(clause, rules)
        if proposal:
            pairs = [(raw, proposal)]
        else:
            # Only split a space-separated list if every part is a full rule.
            words = raw.split()
            pairs = [(w, _proposal(w.translate(_WIDTH).upper(), rules)) for w in words]
            if not all(value for _, value in pairs):
                if _VETO.search(clause):
                    blocked.update(k for k in rules if re.search(_SUBJECTS[k], clause))
                fragments.append((raw, None))
                continue
        for snippet, (key, value) in pairs:
            if values.setdefault(key, value) != value:
                blocked.add(key)
            fragments.append((snippet, key))

    params = {k: v for k, v in values.items() if k not in blocked}
    recognized = [f"{rules[k][0]} {v}{rules[k][1]}" for k, v in params.items()]
    return {
        "params": params,
        "recognized": recognized,
        "unmatched": [raw for raw, key in fragments if key not in params],
    }
