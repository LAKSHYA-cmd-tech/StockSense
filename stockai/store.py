"""Database layer (SQLAlchemy Core).

SQLite (WAL mode) by default for local use; set DATABASE_URL to a PostgreSQL URL in
production, e.g. postgresql+psycopg://user:pass@db:5432/stocksense

All state lives here so the API and the worker can run as separate processes or
containers: prices, news (+ cached sentiment scores), live quotes, forecast outputs,
the forecast log, job status, the API->worker command queue, the watchlist and
alert de-duplication.
"""
from __future__ import annotations

import json
import math
import os
import time
from typing import Any

import pandas as pd
from sqlalchemy import (
    Boolean,
    Column,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    delete,
    event,
    insert,
    select,
    update,
)
from sqlalchemy.engine import Engine

from stockai.config import DATA_DIR

metadata = MetaData()

prices = Table(
    "prices", metadata,
    Column("symbol", String(32), primary_key=True),
    Column("date", String(10), primary_key=True),
    Column("open", Float), Column("high", Float), Column("low", Float),
    Column("close", Float), Column("volume", Float),
)
news = Table(
    "news", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("key", String(32), index=True, nullable=False),
    Column("published", String(40), nullable=False),
    Column("title", Text, nullable=False),
    Column("source", Text), Column("link", Text),
    Column("score_finbert", Float), Column("label_finbert", String(16)),
    Column("score_vader", Float), Column("label_vader", String(16)),
    UniqueConstraint("key", "title", name="uq_news_key_title"),
)
quotes = Table(
    "quotes", metadata,
    Column("ticker", String(32), primary_key=True),
    Column("data", Text), Column("updated_at", Float),
)
outputs = Table(
    "outputs", metadata,
    Column("ticker", String(32), primary_key=True),
    Column("data", Text), Column("updated_at", Float),
)
forecasts = Table(
    "forecasts", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ticker", String(32), index=True, nullable=False),
    Column("for_date", String(10), nullable=False),
    Column("made_at", String(40)), Column("status", String(16), nullable=False),
    Column("pred_ret", Float), Column("prob_up", Float), Column("prob_raw", Float),
    Column("pred_price", Float), Column("base_close", Float),
    Column("model_version", String(40)),
    UniqueConstraint("ticker", "for_date", "status", name="uq_forecast"),
)
jobs = Table(
    "jobs", metadata,
    Column("name", String(40), primary_key=True),
    Column("status", String(16)), Column("started_at", Float), Column("finished_at", Float),
    Column("seconds", Float), Column("message", Text),
)
commands = Table(
    "commands", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("kind", String(32), nullable=False), Column("payload", Text),
    Column("status", String(16), default="queued"), Column("created_at", Float),
    Column("finished_at", Float), Column("result", Text),
)
tickers = Table(
    "tickers", metadata,
    Column("symbol", String(32), primary_key=True),
    Column("name", Text), Column("query", Text),
    Column("enabled", Boolean, default=True), Column("added_at", Float),
)
alerts = Table(
    "alerts", metadata,
    Column("key", String(120), primary_key=True), Column("sent_at", Float),
)
kv = Table(
    "kv", metadata,
    Column("key", String(120), primary_key=True), Column("value", Text),
)

_engine: Engine | None = None


def default_url() -> str:
    return os.getenv("DATABASE_URL") or f"sqlite:///{(DATA_DIR / 'stocksense.db').as_posix()}"


def configure(url: str | None = None) -> Engine:
    """(Re)create the engine; used at start-up and by tests."""
    global _engine
    url = url or default_url()
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    kw: dict[str, Any] = {"future": True, "pool_pre_ping": True}
    if url.startswith("sqlite"):
        kw["connect_args"] = {"check_same_thread": False, "timeout": 30}
    eng = create_engine(url, **kw)
    if url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _pragmas(dbapi_conn, _):  # noqa: ANN001
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.close()
    metadata.create_all(eng)
    _engine = eng
    return eng


def engine() -> Engine:
    return _engine or configure()


def ping() -> bool:
    try:
        with engine().connect() as c:
            c.execute(select(1))
        return True
    except Exception:
        return False


def _clean(v):
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if v is pd.NaT:
        return None
    return v


def _records(df: pd.DataFrame) -> list[dict]:
    return [{k: _clean(v) for k, v in r.items()} for r in df.to_dict("records")]


# ───────────── prices ─────────────
def replace_prices(symbol: str, df: pd.DataFrame) -> None:
    out = pd.DataFrame({
        "symbol": symbol, "date": df.index.strftime("%Y-%m-%d"),
        "open": df["Open"].values, "high": df["High"].values, "low": df["Low"].values,
        "close": df["Close"].values, "volume": df["Volume"].values,
    })
    with engine().begin() as c:
        c.execute(delete(prices).where(prices.c.symbol == symbol))
        if len(out):
            c.execute(insert(prices), _records(out))


def load_prices(symbol: str) -> pd.DataFrame:
    with engine().connect() as c:
        rows = c.execute(select(prices).where(prices.c.symbol == symbol)
                         .order_by(prices.c.date)).mappings().all()
    df = pd.DataFrame(rows, columns=[col.name for col in prices.columns])
    df = df.rename(columns={"open": "Open", "high": "High", "low": "Low",
                            "close": "Close", "volume": "Volume"})
    df.index = pd.to_datetime(df.pop("date"))
    df.index.name = "Date"
    return df.drop(columns=["symbol"])


def prices_updated(symbol: str) -> float | None:
    v = kv_get(f"prices_at:{symbol}")
    return float(v) if v else None


# ───────────── news ─────────────
NEWS_COLS = ["published", "title", "source", "link",
             "score_finbert", "label_finbert", "score_vader", "label_vader"]


def load_news(key: str) -> pd.DataFrame:
    with engine().connect() as c:
        rows = c.execute(select(news).where(news.c.key == key)
                         .order_by(news.c.published)).mappings().all()
    df = pd.DataFrame(rows, columns=[col.name for col in news.columns])
    df = df.drop(columns=["id", "key"])
    df["published"] = pd.to_datetime(df["published"], utc=True, format="ISO8601")
    return df


def replace_news(key: str, df: pd.DataFrame) -> None:
    out = df.copy()
    for col in NEWS_COLS:
        if col not in out:
            out[col] = None
    out = out[NEWS_COLS].drop_duplicates(subset=["title"], keep="first")
    out["published"] = pd.to_datetime(out["published"], utc=True).map(lambda t: t.isoformat())
    out.insert(0, "key", key)
    with engine().begin() as c:
        c.execute(delete(news).where(news.c.key == key))
        if len(out):
            c.execute(insert(news), _records(out))


def news_count(key: str | None = None) -> int:
    from sqlalchemy import func
    q = select(func.count()).select_from(news)
    if key:
        q = q.where(news.c.key == key)
    with engine().connect() as c:
        return int(c.execute(q).scalar() or 0)


# ───────────── JSON blobs: quotes / outputs ─────────────
def _put(table: Table, ticker: str, data: dict) -> None:
    now = time.time()
    payload = json.dumps(data)
    with engine().begin() as c:
        res = c.execute(update(table).where(table.c.ticker == ticker)
                        .values(data=payload, updated_at=now))
        if res.rowcount == 0:
            c.execute(insert(table).values(ticker=ticker, data=payload, updated_at=now))


def _get(table: Table, ticker: str) -> tuple[dict, float] | None:
    with engine().connect() as c:
        r = c.execute(select(table.c.data, table.c.updated_at)
                      .where(table.c.ticker == ticker)).first()
    return (json.loads(r[0]), float(r[1])) if r else None


def put_quote(ticker: str, data: dict) -> None:
    _put(quotes, ticker, data)


def get_quote(ticker: str) -> tuple[dict, float] | None:
    return _get(quotes, ticker)


def put_output(ticker: str, data: dict) -> None:
    _put(outputs, ticker, data)


def get_output(ticker: str) -> dict | None:
    r = _get(outputs, ticker)
    return r[0] if r else None


def delete_output(ticker: str) -> None:
    with engine().begin() as c:
        c.execute(delete(outputs).where(outputs.c.ticker == ticker))
        c.execute(delete(quotes).where(quotes.c.ticker == ticker))


# ───────────── forecasts log ─────────────
def upsert_forecast(row: dict) -> None:
    keys = (forecasts.c.ticker == row["ticker"]) & (forecasts.c.for_date == row["for_date"]) \
        & (forecasts.c.status == row["status"])
    with engine().begin() as c:
        c.execute(delete(forecasts).where(keys))
        c.execute(insert(forecasts).values(**{k: _clean(v) for k, v in row.items()}))


def load_forecasts(ticker: str | None = None) -> pd.DataFrame:
    q = select(forecasts).order_by(forecasts.c.for_date, forecasts.c.made_at)
    if ticker:
        q = q.where(forecasts.c.ticker == ticker)
    with engine().connect() as c:
        rows = c.execute(q).mappings().all()
    return pd.DataFrame(rows, columns=[col.name for col in forecasts.columns])


# ───────────── jobs ─────────────
def job_started(name: str) -> None:
    _upsert_job(name, status="running", started_at=time.time(), message=None)


def job_finished(name: str, ok: bool, message: str | None = None) -> None:
    now = time.time()
    with engine().connect() as c:
        r = c.execute(select(jobs.c.started_at).where(jobs.c.name == name)).first()
    started = r[0] if r and r[0] else now
    _upsert_job(name, status="ok" if ok else "error", finished_at=now,
                seconds=round(now - started, 1), message=message)


def _upsert_job(name: str, **vals) -> None:
    with engine().begin() as c:
        res = c.execute(update(jobs).where(jobs.c.name == name).values(**vals))
        if res.rowcount == 0:
            c.execute(insert(jobs).values(name=name, **vals))


def all_jobs() -> list[dict]:
    with engine().connect() as c:
        return [dict(r) for r in c.execute(select(jobs).order_by(jobs.c.name)).mappings().all()]


# ───────────── command queue (API -> worker) ─────────────
def enqueue(kind: str, payload: dict | None = None) -> int:
    with engine().begin() as c:
        res = c.execute(insert(commands).values(kind=kind, payload=json.dumps(payload or {}),
                                                status="queued", created_at=time.time()))
        return int(res.inserted_primary_key[0])


def claim_next() -> dict | None:
    with engine().begin() as c:
        r = c.execute(select(commands).where(commands.c.status == "queued")
                      .order_by(commands.c.id).limit(1)).mappings().first()
        if not r:
            return None
        got = c.execute(update(commands).where((commands.c.id == r["id"]) &
                                               (commands.c.status == "queued"))
                        .values(status="running"))
        if got.rowcount == 0:
            return None
    d = dict(r)
    d["payload"] = json.loads(d["payload"] or "{}")
    return d


def finish_command(cid: int, ok: bool, result: str = "") -> None:
    with engine().begin() as c:
        c.execute(update(commands).where(commands.c.id == cid)
                  .values(status="done" if ok else "error", finished_at=time.time(),
                          result=result[:2000]))


def get_command(cid: int) -> dict | None:
    with engine().connect() as c:
        r = c.execute(select(commands).where(commands.c.id == cid)).mappings().first()
    return dict(r) if r else None


def pending_commands(kind: str | None = None) -> list[dict]:
    q = select(commands).where(commands.c.status.in_(["queued", "running"]))
    if kind:
        q = q.where(commands.c.kind == kind)
    with engine().connect() as c:
        return [dict(r) for r in c.execute(q).mappings().all()]


# ───────────── watchlist ─────────────
def list_tickers(enabled_only: bool = True) -> list[dict]:
    q = select(tickers).order_by(tickers.c.added_at, tickers.c.symbol)
    if enabled_only:
        q = q.where(tickers.c.enabled.is_(True))
    with engine().connect() as c:
        return [dict(r) for r in c.execute(q).mappings().all()]


def add_ticker(symbol: str, name: str, query: str) -> None:
    with engine().begin() as c:
        res = c.execute(update(tickers).where(tickers.c.symbol == symbol)
                        .values(name=name, query=query, enabled=True))
        if res.rowcount == 0:
            c.execute(insert(tickers).values(symbol=symbol, name=name, query=query,
                                             enabled=True, added_at=time.time()))


def disable_ticker(symbol: str) -> None:
    with engine().begin() as c:
        c.execute(update(tickers).where(tickers.c.symbol == symbol).values(enabled=False))


def ticker_count() -> int:
    from sqlalchemy import func
    with engine().connect() as c:
        return int(c.execute(select(func.count()).select_from(tickers)).scalar() or 0)


# ───────────── alerts de-dup + small key/value ─────────────
def alert_due(key: str, cooldown: float) -> bool:
    now = time.time()
    with engine().begin() as c:
        r = c.execute(select(alerts.c.sent_at).where(alerts.c.key == key)).first()
        if r and now - r[0] < cooldown:
            return False
        if r:
            c.execute(update(alerts).where(alerts.c.key == key).values(sent_at=now))
        else:
            c.execute(insert(alerts).values(key=key, sent_at=now))
    return True


def kv_set(key: str, value: str) -> None:
    with engine().begin() as c:
        res = c.execute(update(kv).where(kv.c.key == key).values(value=value))
        if res.rowcount == 0:
            c.execute(insert(kv).values(key=key, value=value))


def kv_get(key: str) -> str | None:
    with engine().connect() as c:
        r = c.execute(select(kv.c.value).where(kv.c.key == key)).first()
    return r[0] if r else None
