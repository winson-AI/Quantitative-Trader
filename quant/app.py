import threading
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree.ElementTree import ParseError

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import desk, regime_service, review, sentinel, sentinel_learning, store
from .catalog import CATALOG, INDICES, MARKETS, resolve
from .research import read_papers
from .sessions import market_clock
from .strategies import STRATEGIES
from .tuning import router as tuning_router


@asynccontextmanager
async def lifespan(app):
    store.init()
    stop = threading.Event()
    runners = [
        threading.Thread(target=work, args=(stop,), daemon=True)
        for work in (
            desk.worker,
            sentinel.worker,
            review.worker,
            sentinel_learning.worker,
            regime_service.worker,
        )
    ]
    for runner in runners:
        runner.start()
    try:
        yield
    finally:
        stop.set()
        for runner in runners:
            runner.join(timeout=15)


app = FastAPI(title="QuantFlow", lifespan=lifespan)
app.include_router(tuning_router)
app.include_router(sentinel.router)
app.include_router(review.router)
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
)
app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.exception_handler(RequestValidationError)
async def validation_errors(request: Request, exc: RequestValidationError):
    if request.url.path == "/api/sentinel":
        return JSONResponse(
            {"detail": "请检查合约代码、方向、价位和往返成本"}, status_code=422
        )
    # Standard validation errors can include the original request body.
    if request.url.path.startswith("/api/tuning/"):
        return JSONResponse(
            {
                "detail": "请检查标的、参数类型与成本。经验最多 1500 字，Tick 最多 5 MiB。"
            },
            status_code=422,
        )
    return await request_validation_exception_handler(request, exc)


@app.middleware("http")
async def local_requests(request: Request, call_next):
    if request.method != "GET":
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "请从本机页面访问"}, status_code=403)
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/dashboard")
def dashboard():
    now = desk.now_utc()
    return {
        "now": now.isoformat(),
        "syncing": desk.sync_lock.locked(),
        "clocks": {m: market_clock(m, now) for m in MARKETS},
        "indices": [desk.quote(a, now) for a in INDICES],
        "watch": [desk.quote(a, now) for a in desk.watch()],
        "strategies": STRATEGIES,
        "catalog": CATALOG,
    }


@app.get("/api/detail/{symbol}")
def details(
    symbol: str,
    fee: float = Query(10, ge=0, le=500),
    days: int = Query(0, ge=0, le=5000),
):
    asset = next((a for a in desk.watch() + INDICES if a["symbol"] == symbol), None)
    if not asset:
        raise HTTPException(404, "未找到该标的")
    return desk.detail(asset, desk.now_utc(), fee, days)


class Selection(BaseModel):
    symbol: str = Field(min_length=1, max_length=15)
    kind: str


@app.post("/api/watch")
def add(selection: Selection):
    try:
        asset = resolve(selection.symbol, selection.kind)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    with desk.watch_lock:
        if store.get("watch", asset["symbol"]):
            raise HTTPException(409, "已在自选列表中")
        if len(desk.watch()) >= 60:
            raise HTTPException(400, "自选列表最多支持 60 个标的")
        try:
            desk.pull(asset, desk.now_utc())
        except Exception as exc:
            raise HTTPException(
                422, "无法验证行情，请检查代码、资产类型和网络连接"
            ) from exc
        store.write("watch", asset["symbol"], asset)
    return asset


@app.delete("/api/watch/{symbol}")
def remove(symbol: str):
    with desk.watch_lock:
        store.delete("watch", symbol)
    return {"removed": symbol}


@app.post("/api/refresh")
def manual_refresh():
    if not desk.sync_lock.acquire(False):
        raise HTTPException(409, "正在同步行情，请稍候")
    try:
        desk.refresh(desk.watch() + INDICES, desk.now_utc())
    finally:
        desk.sync_lock.release()
    return dashboard()


@app.get("/api/reports")
def reports():
    now = desk.now_utc()
    history = sorted(
        store.items("reports").values(), key=lambda r: r["created"], reverse=True
    )
    return {
        "preview": [desk.make_report(m, now, "preview") for m in MARKETS],
        "history": [r for r in history if r["entries"]][:45],
    }


papers_lock = threading.Lock()


@app.get("/api/papers")
def papers():
    with papers_lock:
        now = desk.now_utc()
        cached = store.get("research", "feed", {})
        if now.timestamp() - cached.get("timestamp", 0) >= 3600:
            try:
                result = {
                    "papers": read_papers(),
                    "timestamp": now.timestamp(),
                    "fetched": now.isoformat(),
                }
                store.write("research", "feed", result)
                return result
            except (httpx.HTTPError, ParseError, ValueError):
                return {**cached, "error": "未能连接 arXiv，暂时仅显示本地记录"}
        return cached


DIST = Path(__file__).resolve().parents[1] / "web/dist"
if DIST.exists():
    app.mount("/", StaticFiles(directory=DIST, html=True), name="web")
