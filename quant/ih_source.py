"""Watch the rule paragraph only. A publication can never run code or change thresholds."""

import re
from datetime import timedelta
from hashlib import sha256
from html import unescape

import httpx

from . import store

URL = "https://finance.sina.com.cn/stock/stockzmt/2020-01-03/doc-iihnzhfz9995420.shtml"
NAME = "海通量化团队 · 海量专题 152 · 尾盘涨幅单因子"
VERSION = "a7102cb3a707f9236ad350e6e38f89ab9adb22830a67d43b791a5e033114e693"


def fingerprint(text):
    plain = re.sub(r"\s+", "", unescape(re.sub(r"<[^>]+>", "", text)))
    start = plain.find("尾盘涨幅反映")
    end = plain.find("尾盘涨幅单因子策略表现", start)
    if start < 0 or end <= start or "海通量化团队" not in plain:
        return ""
    return sha256(plain[start:end].encode()).hexdigest()


def status(now):
    result = store.get("ih_source", "current", {})
    if (
        not result
        or not 0 <= now.timestamp() - result.get("stamp", 0) <= 36 * 3600
        or result.get("expected") != VERSION
        or (result.get("status") == "verified" and result.get("fingerprint") != VERSION)
    ):
        result = dict(result, status="unavailable", error="公开规则待重新核验")
    return {"name": NAME, "url": URL, "checked": "", **result}


def refresh(now):
    old = status(now)
    if (
        old.get("stamp", 0) <= now.timestamp() < old.get("retry", 0)
        and old.get("expected") == VERSION
    ):
        return old
    result = {
        "name": NAME,
        "url": URL,
        "checked": now.isoformat(timespec="seconds"),
        "stamp": now.timestamp(),
        "expected": VERSION,
    }
    try:
        response = httpx.get(URL, timeout=10)
        response.raise_for_status()
        digest = fingerprint(response.content.decode("utf-8"))
        valid = digest == VERSION
        result.update(
            status="verified" if valid else "changed",
            fingerprint=digest,
            error="" if valid else "原文规则有变，等待人工核对",
        )
    except (httpx.HTTPError, UnicodeError):
        result.update(status="unavailable", error="公开规则暂无法联网核实")
    result["retry"] = (
        now + timedelta(hours=24 if result["status"] == "verified" else 1)
    ).timestamp()
    store.write_many(
        [
            ("ih_source", "current", result),
            ("ih_source_checks", result["checked"], result),
        ]
    )
    return result
