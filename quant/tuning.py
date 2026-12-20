"""Local rule proposals and immutable, freshly priced comparison runs."""

import json
from hashlib import sha256
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import desk, store, twoday
from .catalog import INDICES
from .experience import interpret_experience
from .sessions import market_clock
from .strategies import PARAMS, WARMUP, analyze, normalize_params
from .ticks import summarize_ticks

router = APIRouter(prefix="/api/tuning")
RECENT_DAYS = 60


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    symbol: str
    strategy: str
    experience: str = Field("", max_length=1500)
    ticks: str = Field("", max_length=5 * 1024 * 1024)


class Submission(Draft):
    base_id: str | None = None
    prior_id: str | None = None
    correction_id: str | None = None
    params: dict = Field(default_factory=dict)
    fee: float = Field(10, ge=0, le=500)


class Adoption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_id: str | None
    id: str | None


def _asset(symbol, strategy):
    if strategy not in PARAMS:
        raise HTTPException(400, "未知策略")
    for asset in desk.watch() + INDICES:
        if asset["symbol"] == symbol:
            return asset
    raise HTTPException(404, "请先将该标的加入自选")


def _area(symbol, strategy):
    return f"tuning/{symbol}/{strategy}"


def _find(symbol, strategy, run_id):
    report = store.get(_area(symbol, strategy), run_id)
    if not report:
        raise HTTPException(404, "未找到本标的、本策略的验证记录")
    return report


def _active(symbol, strategy):
    return store.get("rules", symbol, {}).get(strategy, {})


def _check_base(symbol, strategy, previous):
    active = _active(symbol, strategy)
    if active.get("id") != previous:
        raise HTTPException(409, "当前规则已变化，请重新载入后验证")
    return active.get("params") or normalize_params(strategy)


def _fingerprint(bars):
    # Bind later adoption to this exact adjusted daily history, including revisions.
    return sha256(
        json.dumps(bars, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@router.get("/{symbol}/{strategy}")
def context(symbol: str, strategy: str):
    _asset(symbol, strategy)
    active = _active(symbol, strategy)
    return {
        "fields": PARAMS[strategy],
        "base_id": active.get("id"),
        "params": active.get("params") or normalize_params(strategy),
        "history": store.recent(_area(symbol, strategy), 25),
        "library": list(
            reversed(store.items(f"experience/{symbol}/{strategy}").values())
        ),
    }


@router.post("/preview")
def preview(draft: Draft):
    asset = _asset(draft.symbol, draft.strategy)
    try:
        parsed = {"recognized": [], "unmatched": [], "params": {}}
        ticks = None
        if draft.experience.strip():
            parsed = interpret_experience(draft.experience, draft.strategy)
        if draft.ticks.strip():
            ticks = summarize_ticks(draft.ticks, asset, desk.now_utc())
            # Explicit experience, then manual overrides, take precedence.
            parsed["params"] = {
                k: ticks[k] for k in ("stop_loss", "take_profit")
            } | parsed["params"]
        return {**parsed, "ticks": ticks}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _compare(bars, strategy, fee, params, days):
    full = analyze(bars, strategy, fee, params=params)
    recent = analyze(bars, strategy, fee, params=params, days=days)["backtest"]
    full["backtest"].pop("equity")
    for window in (full["backtest"], recent):
        window["exits"] = len(window.pop("risk_exits", []))
    return {
        "full": full["backtest"],
        "recent": recent,
        "signal": full["signal"],
        "reason": full["reason"],
        "condition": full["condition"],
    }


def _regress(draft, asset, original, candidate, evidence):
    # A submission must never borrow an earlier successful cache on network failure.
    desk.update(asset, desk.now_utc())
    q = desk.quote(asset, desk.now_utc(), full=True)
    if q["issue"]:
        raise HTTPException(503, "本次联网回归未完成，未采用缓存。" + q["issue"])
    bars = q["bars"]
    try:
        pair = twoday.daily(
            bars,
            draft.strategy,
            draft.fee,
            original,
            candidate,
            asset["market"],
            q["date"],
        )
    except ValueError as exc:
        raise HTTPException(503, "两日回归未完成。" + str(exc)) from exc
    days = min(RECENT_DAYS, len(bars) - WARMUP)
    tick = evidence["ticks"]
    later = None
    if tick:
        later = sum(b["date"] > tick["last_date"] for b in bars[WARMUP:])
        if later:
            days = min(days, later)
    before = _compare(bars, draft.strategy, draft.fee, original, days)
    after = _compare(bars, draft.strategy, draft.fee, candidate, days)
    # Store the two recent curves once. Full-history numbers are descriptive
    # when the supplied calibration data overlap the period.
    equity = [
        {"date": a["date"], "value": a["value"], "benchmark": b["value"]}
        for a, b in zip(
            after["recent"].pop("equity"), before["recent"].pop("equity"), strict=True
        )
    ]
    timestamp = desk.now_utc()
    if q["date"] != market_clock(asset["market"], timestamp)["last_close_date"]:
        raise HTTPException(409, "验证期间市场已收盘，请重新联网验证")
    return {
        "id": uuid4().hex,
        "created": timestamp.isoformat(),
        "symbol": draft.symbol,
        "strategy": draft.strategy,
        "fee": draft.fee,
        "base_id": draft.base_id,
        "prior_id": draft.prior_id,
        "correction_id": draft.correction_id,
        "two_day": pair,
        "original": original,
        "params": candidate,
        "before": before,
        "after": after,
        "equity": equity,
        "recent_days": days,
        "later_days": later,
        "tick_summary": tick,
        "recognized": evidence["recognized"],
        "fingerprint": _fingerprint(bars),
        "market_data": {
            k: q[k]
            for k in ("count", "source", "url", "verification", "date", "fetched")
        },
    }


@router.post("/validate")
def validate(draft: Submission):
    asset = _asset(draft.symbol, draft.strategy)
    if draft.prior_id:
        if draft.ticks or draft.experience or draft.params or draft.correction_id:
            raise HTTPException(422, "复验仅使用已保存的参数")
        prior = _find(draft.symbol, draft.strategy, draft.prior_id)
        evidence = {
            "ticks": prior["tick_summary"],
            "params": prior["params"],
            "recognized": prior["recognized"],
        }
    elif draft.correction_id:
        if draft.ticks or draft.experience:
            raise HTTPException(422, "修正已保存的经验时，请直接修改参数")
        prior = _find(draft.symbol, draft.strategy, draft.correction_id)
        evidence = {
            "ticks": prior["tick_summary"],
            "params": prior["params"],
            "recognized": prior["recognized"],
        }
    else:
        evidence = preview(draft)
        if evidence["unmatched"]:
            raise HTTPException(
                422, "存在未识别或冲突的经验，请先解析并修改，或使用手动参数"
            )
    with desk.sync_lock:
        original = _check_base(draft.symbol, draft.strategy, draft.base_id)
        try:
            candidate = normalize_params(
                draft.strategy, original | evidence["params"] | draft.params
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if candidate == original:
            if not draft.prior_id:
                raise HTTPException(422, "候选规则与当前规则相同，请修改参数后再提交")
            # Re-check an already active version against its previous baseline.
            original = prior["original"]
        run = _regress(draft, asset, original, candidate, evidence)
        store.write(_area(draft.symbol, draft.strategy), run["id"], run)
        return run


@router.post("/{symbol}/{strategy}/apply")
def apply(symbol: str, strategy: str, choice: Adoption):
    from .review import adoption_rows

    with desk.sync_lock:
        asset = _asset(symbol, strategy)
        original = _check_base(symbol, strategy, choice.base_id)
        active = store.get("rules", symbol, {})
        rows = []
        if choice.id is None:
            active.pop(strategy, None)
        else:
            run = _find(symbol, strategy, choice.id)
            q = desk.quote(asset, desk.now_utc(), full=True)
            if (
                not run.get("two_day")
                or q["issue"]
                or q["date"] != run["market_data"]["date"]
                or _fingerprint(q["bars"]) != run["fingerprint"]
                or run["original"] != original
                or run["base_id"] != choice.base_id
            ):
                raise HTTPException(409, "行情或原规则已变化，请先用最新数据复验")
            params = normalize_params(strategy, run["params"])
            fields = PARAMS[strategy]
            summary = " · ".join(
                f"{spec['label']} {params[key]:g}{spec['unit']}"
                for key, spec in fields.items()
                if params[key] != spec["default"]
            )
            if summary:
                active[strategy] = {
                    "id": choice.id,
                    "params": params,
                    "summary": summary,
                    "date": q["date"],
                }
                memory = {
                    "id": run["id"],
                    "date": q["date"],
                    "saved": desk.now_utc().isoformat(),
                    "params": params,
                    "fee": run["fee"],
                    "summary": summary,
                    "parent": run.get("correction_id")
                    or run.get("prior_id")
                    or run.get("base_id"),
                    "tick_days": (run.get("tick_summary") or {}).get("days", 0),
                }
                rows.append((f"experience/{symbol}/{strategy}", choice.id, memory))
                rows.extend(adoption_rows(run))
            else:
                active.pop(strategy, None)
        store.write_many([("rules", symbol, active), *rows])
    return context(symbol, strategy)
