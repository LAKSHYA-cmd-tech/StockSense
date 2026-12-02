"""StockSense API: a light, stateless service that only reads the database.
All heavy and scheduled work happens in the worker (python -m stockai.worker).

    uvicorn api.main:app --port 8000

Environment:
  DATABASE_URL     database (default: SQLite in data/)
  ADMIN_TOKEN      required for admin endpoints (send as header X-API-Key)
  CORS_ORIGINS     comma-separated allowed origins (default: Vite dev server)
  RATE_LIMIT       requests per minute per client IP (default 240)
  SENTRY_DSN       error tracking (optional)
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from stockai import __version__, logs, registry, store
from stockai.config import WEB_DIST
from stockai.market_calendar import market_status
from stockai.tickers import active_tickers

log = logs.get("api")
SYMBOL_RE = re.compile(r"^[A-Z0-9&\-]{1,20}\.(NS|BO)$")
STALE_QUOTE_S = 600


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logs.setup("api")
    store.configure()
    active_tickers()       # seeds the watchlist on a fresh database
    yield


app = FastAPI(title="StockSense API", version=__version__, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.getenv(
        "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()],
    allow_methods=["GET", "POST", "DELETE"], allow_headers=["Content-Type", "X-API-Key"],
)

# ───────────── metrics ─────────────
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest  # noqa: E402
from prometheus_client.core import REGISTRY, GaugeMetricFamily  # noqa: E402

HTTP_REQUESTS = Counter("stocksense_http_requests_total", "HTTP requests", ["route", "status"])
HTTP_LATENCY = Histogram("stocksense_http_request_seconds", "HTTP latency", ["route"])


class StateCollector:
    """Gauges computed from the database at scrape time (works across processes)."""

    def collect(self):
        now = time.time()
        qa = GaugeMetricFamily("stocksense_quote_age_seconds", "Seconds since the live quote was updated", labels=["ticker"])
        pu = GaugeMetricFamily("stocksense_forecast_prob_up", "Calibrated P(up) of the latest forecast", labels=["ticker"])
        js = GaugeMetricFamily("stocksense_job_ok", "1 if the job's last run succeeded", labels=["job"])
        jt = GaugeMetricFamily("stocksense_job_last_finished_timestamp", "Last time the job finished", labels=["job"])
        hb = GaugeMetricFamily("stocksense_worker_heartbeat_age_seconds", "Seconds since the worker heartbeat")
        try:
            for t in active_tickers():
                q = store.get_quote(t)
                if q:
                    qa.add_metric([t], now - q[1])
                out = store.get_output(t)
                if out:
                    pu.add_metric([t], out["prediction"]["prob_up"])
            for j in store.all_jobs():
                js.add_metric([j["name"]], 1.0 if j["status"] == "ok" else 0.0)
                if j["finished_at"]:
                    jt.add_metric([j["name"]], j["finished_at"])
            beat = store.kv_get("worker_heartbeat")
            if beat:
                hb.add_metric([], now - float(beat))
        except Exception as exc:  # never break /metrics
            log.warning("metrics collection failed: %s", exc)
        yield from (qa, pu, js, jt, hb)


REGISTRY.register(StateCollector())

# ───────────── middleware: rate limiting, security headers, metrics ─────────────
RATE_LIMIT = int(os.getenv("RATE_LIMIT", "240"))
_hits: dict[str, deque] = defaultdict(deque)


def _route_name(request: Request) -> str:
    route = request.scope.get("route")
    return getattr(route, "path", None) or ("/static" if not request.url.path.startswith("/api") else "unknown")


def _rate_limited(request: Request) -> bool:
    path = request.url.path
    if not path.startswith("/api/"):
        return False
    ip = request.client.host if request.client else "unknown"
    now = time.time()
    dq = _hits[ip]
    while dq and now - dq[0] > 60:
        dq.popleft()
    limit = max(1, RATE_LIMIT // 8) if path.startswith("/api/admin") or request.method != "GET" else RATE_LIMIT
    if len(dq) >= limit:
        return True
    dq.append(now)
    return False


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    start = time.time()
    if _rate_limited(request):
        response = JSONResponse({"detail": "Too many requests"}, status_code=429,
                                headers={"Retry-After": "60"})
        route = "rate_limited"
    else:
        response = await call_next(request)
        route = _route_name(request)
    HTTP_REQUESTS.labels(route, str(response.status_code)).inc()
    if not path.endswith("/stream"):
        HTTP_LATENCY.labels(route).observe(time.time() - start)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if not path.startswith("/api") and not path.startswith("/docs") and path != "/openapi.json":
        response.headers.setdefault("Content-Security-Policy", (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; "
            "manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'"))
    return response


# ───────────── auth ─────────────
def require_admin(x_api_key: str | None = Header(default=None)) -> None:
    token = os.getenv("ADMIN_TOKEN")
    if not token:
        raise HTTPException(403, "Admin endpoints are disabled (ADMIN_TOKEN not set)")
    if not x_api_key or not secrets.compare_digest(x_api_key, token):
        raise HTTPException(401, "Invalid or missing API key")


# ───────────── helpers ─────────────
def _check(ticker: str) -> str:
    t = ticker.upper()
    if t not in active_tickers():
        raise HTTPException(404, f"Unknown ticker {ticker}")
    return t


def _quote(t: str) -> dict:
    q = store.get_quote(t)
    if q:
        data, at = q
        return {**data, "stored_at": at, "stale": time.time() - at > STALE_QUOTE_S}
    d = store.get_output(t)
    if d is None:
        raise HTTPException(503, "No quote yet")
    return {"ticker": t, "price": d["last_close"], "prev_close": d["prev_close"],
            "change": round(d["last_close"] - d["prev_close"], 2), "change_pct": d["change_pct"],
            "as_of": d["updated_at"], "intraday": [], "live": False, "stale": True}


def _worker_alive() -> tuple[bool, float | None]:
    beat = store.kv_get("worker_heartbeat")
    age = time.time() - float(beat) if beat else None
    return (age is not None and age < 120), age


# ───────────── public endpoints ─────────────
@app.get("/api/health")
def health():
    db_ok = store.ping()
    alive, age = _worker_alive() if db_ok else (False, None)
    quote_ages = {}
    if db_ok:
        for t in active_tickers():
            q = store.get_quote(t)
            quote_ages[t] = round(time.time() - q[1]) if q else None
    body = {"status": "ok" if db_ok and alive else "degraded", "version": __version__,
            "database": db_ok, "worker_alive": alive,
            "worker_heartbeat_age_s": round(age) if age is not None else None,
            "live_model": registry.current_version(), "quote_age_s": quote_ages,
            "tickers_ready": [t for t in quote_ages if store.get_output(t)] if db_ok else []}
    return JSONResponse(body, status_code=200 if db_ok else 503)


@app.get("/api/market")
def market():
    any_out = next((d for t in active_tickers() if (d := store.get_output(t))), None)
    sched = store.kv_get("schedule")
    return {"status": market_status(), "indices": (any_out or {}).get("market", {}),
            "schedule": json.loads(sched) if sched else {}}


@app.get("/api/system")
def system():
    from stockai.pipeline import overall_track_record

    alive, age = _worker_alive()
    sched = store.kv_get("schedule")
    tickers = []
    for t in active_tickers():
        q, out = store.get_quote(t), store.get_output(t)
        tickers.append({"ticker": t, "quote_age_s": round(time.time() - q[1]) if q else None,
                        "forecast_for": out["prediction"]["for_date"] if out else None,
                        "forecast_status": out["prediction"]["status"] if out else None,
                        "forecast_made_at": out["updated_at"] if out else None,
                        "headlines": store.news_count(t)})
    try:
        live = overall_track_record(60)
    except Exception:
        live = {"n": 0, "accuracy": None}
    return {
        "version": __version__, "worker_alive": alive,
        "worker_heartbeat_age_s": round(age) if age is not None else None,
        "jobs": store.all_jobs(), "schedule": json.loads(sched) if sched else {},
        "tickers": tickers, "models": registry.list_versions(),
        "promotions": registry.history()[-10:][::-1], "live_track_record": live,
        "pending_commands": [{k: c[k] for k in ("id", "kind", "status", "created_at")}
                             for c in store.pending_commands()],
        "market_headlines": store.news_count("MARKET"),
        "quote_provider": os.getenv("QUOTE_PROVIDER", "yahoo"),
        "admin_enabled": bool(os.getenv("ADMIN_TOKEN")),
    }


@app.get("/api/tickers")
def tickers():
    out = []
    for t, info in active_tickers().items():
        d = store.get_output(t)
        q = store.get_quote(t)
        out.append({
            "ticker": t, "name": info["name"], "ready": d is not None,
            "last_close": d and d["last_close"], "change_pct": d and d["change_pct"],
            "live_price": q[0].get("price") if q else None,
            "live_change_pct": q[0].get("change_pct") if q else None,
            "prediction": d and d["prediction"], "sentiment": d and d["sentiment"],
            "updated_at": d and d["updated_at"],
        })
    return out


@app.get("/api/stock/{ticker}")
def stock(ticker: str):
    t = _check(ticker)
    d = store.get_output(t)
    if d is None:
        raise HTTPException(404, f"No forecast yet for {t}; the worker is preparing it")
    d["refreshing"] = any(c["payload"] and t in c["payload"] for c in store.pending_commands("refresh"))
    d["market_status"] = market_status()
    return d


@app.get("/api/quote/{ticker}")
def quote(ticker: str):
    return _quote(_check(ticker))


@app.get("/api/news/{ticker}")
def news(ticker: str, limit: int = 30):
    t = _check(ticker)
    d = store.get_output(t)
    return d["news"][: max(1, min(limit, 60))] if d else []


@app.get("/api/stream/{ticker}")
async def stream(ticker: str, request: Request):
    """Server-Sent Events. The worker writes quotes to the DB; this pushes them as
    soon as they change (checked every 2 s), with a heartbeat at least every 15 s."""
    t = _check(ticker)

    def snapshot() -> dict:
        watch, stamps = {}, []
        for sym in active_tickers():
            q = store.get_quote(sym)
            if q:
                watch[sym] = {"price": q[0].get("price"), "change_pct": q[0].get("change_pct")}
                stamps.append(q[1])
        d = store.get_output(t) or {}
        return {"quote": _quote(t) if (store.get_quote(t) or d) else None,
                "watch": watch, "market_status": market_status(),
                "forecast_updated_at": d.get("updated_at"),
                "news_updated_at": d.get("news_updated_at"),
                "_stamp": (max(stamps) if stamps else 0, d.get("updated_at"), d.get("news_updated_at"))}

    async def events():
        last_stamp, last_sent = None, 0.0
        while not await request.is_disconnected():
            snap = await asyncio.to_thread(snapshot)
            stamp = snap.pop("_stamp")
            if stamp != last_stamp or time.time() - last_sent > 15:
                snap["sent_at"] = time.time()
                yield f"data: {json.dumps(snap)}\n\n"
                last_stamp, last_sent = stamp, time.time()
            await asyncio.sleep(2)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


# ───────────── admin endpoints (X-API-Key) ─────────────
class NewTicker(BaseModel):
    symbol: str = Field(..., examples=["ITC.NS"])
    name: str | None = None
    query: str | None = None


@app.get("/api/admin/check", dependencies=[Depends(require_admin)])
def admin_check():
    return {"ok": True}


@app.post("/api/refresh/{ticker}", status_code=202, dependencies=[Depends(require_admin)])
def refresh(ticker: str):
    t = _check(ticker)
    if any(c["payload"] and t in c["payload"] for c in store.pending_commands("refresh")):
        return {"status": "already queued", "ticker": t}
    return {"status": "queued", "ticker": t, "command_id": store.enqueue("refresh", {"ticker": t})}


@app.post("/api/admin/tickers", status_code=202, dependencies=[Depends(require_admin)])
def add_ticker(body: NewTicker):
    sym = body.symbol.upper().strip()
    if not SYMBOL_RE.match(sym):
        raise HTTPException(422, "Use an NSE/BSE symbol such as ITC.NS or 500325.BO")
    if sym in active_tickers():
        raise HTTPException(409, f"{sym} is already on the watchlist")
    if len(active_tickers()) >= int(os.getenv("MAX_TICKERS", "20")):
        raise HTTPException(422, "Watchlist is full")
    cid = store.enqueue("add_ticker", {"symbol": sym, "name": body.name, "query": body.query})
    return {"status": "queued", "symbol": sym, "command_id": cid}


@app.delete("/api/admin/tickers/{ticker}", status_code=202, dependencies=[Depends(require_admin)])
def remove_ticker(ticker: str):
    t = _check(ticker)
    if len(active_tickers()) <= 1:
        raise HTTPException(422, "Keep at least one stock")
    return {"status": "queued", "command_id": store.enqueue("remove_ticker", {"symbol": t})}


@app.post("/api/admin/retrain", status_code=202, dependencies=[Depends(require_admin)])
def retrain():
    if store.pending_commands("retrain"):
        return {"status": "already queued"}
    return {"status": "queued", "command_id": store.enqueue("retrain")}


@app.post("/api/admin/sync-news", status_code=202, dependencies=[Depends(require_admin)])
def sync_news():
    if store.pending_commands("sync_news"):
        return {"status": "already queued"}
    return {"status": "queued", "command_id": store.enqueue("sync_news")}


@app.post("/api/admin/learn-now", status_code=202, dependencies=[Depends(require_admin)])
def learn_now():
    if store.pending_commands("continuous_learn"):
        return {"status": "already queued"}
    return {"status": "queued", "command_id": store.enqueue("continuous_learn")}


@app.get("/api/commands/{cid}")
def command_status(cid: int):
    c = store.get_command(cid)
    if not c:
        raise HTTPException(404, "Unknown command")
    return {k: c[k] for k in ("id", "kind", "status", "created_at", "finished_at", "result")}


# ───────────── dashboard (built React app) ─────────────
if WEB_DIST.exists():
    from fastapi.staticfiles import StaticFiles

    class ImmutableStatic(StaticFiles):
        """Hashed build files never change: let browsers cache them for a year."""

        async def get_response(self, path, scope):
            resp = await super().get_response(path, scope)
            if resp.status_code == 200:
                resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            return resp

    app.mount("/assets", ImmutableStatic(directory=WEB_DIST / "assets"), name="assets")
    NO_CACHE = {"Cache-Control": "no-cache"}   # always revalidate, so new deploys show up

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        f = (WEB_DIST / path).resolve()
        if path and f.is_file() and WEB_DIST.resolve() in f.parents:
            return FileResponse(f, headers=NO_CACHE if f.suffix in (".js", ".webmanifest", ".html") else None)
        return FileResponse(WEB_DIST / "index.html", headers=NO_CACHE)
