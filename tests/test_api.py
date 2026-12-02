import pandas as pd
import pytest
from fastapi.testclient import TestClient

import api.main as main
from stockai import store

SAMPLE = {
    "ticker": "TCS.NS", "name": "Tata Consultancy Services", "updated_at": "2026-12-01T10:00:00+00:00",
    "last_date": "2026-12-01", "last_close": 2600.0, "prev_close": 2580.0, "change_pct": 0.78,
    "prediction": {"for_date": "2026-12-02", "return_pct": 0.2, "price": 2605.2, "prob_up": 0.56,
                   "direction": "up", "model": "LSTM", "status": "final", "made_at": "x", "confidence": "medium"},
    "sentiment": {"latest": 0.1, "latest_count": 2, "latest_label": "positive", "week": 0.05,
                  "week_count": 9, "week_label": "positive", "engine": "finbert"},
    "model": {}, "history": [], "test_series": [],
    "news": [{"title": f"headline {i}", "label": "neutral"} for i in range(50)],
}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    main._hits.clear()
    store.put_output("TCS.NS", SAMPLE)
    return TestClient(main.app)


def test_health_reports_degraded_without_worker(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["database"] is True and body["worker_alive"] is False and body["status"] == "degraded"
    store.kv_set("worker_heartbeat", str(__import__("time").time()))
    assert client.get("/api/health").json()["status"] == "ok"


def test_tickers_stock_news(client):
    rows = {t["ticker"]: t for t in client.get("/api/tickers").json()}
    assert rows["TCS.NS"]["ready"] is True and rows["INFY.NS"]["ready"] is False
    assert client.get("/api/stock/tcs.ns").json()["prediction"]["direction"] == "up"
    assert len(client.get("/api/news/TCS.NS?limit=10").json()) == 10
    assert client.get("/api/stock/FAKE.NS").status_code == 404
    assert client.get("/api/stock/INFY.NS").status_code == 404


def test_quote_comes_from_worker_or_falls_back(client):
    q = client.get("/api/quote/TCS.NS").json()
    assert q["live"] is False and q["price"] == 2600.0
    store.put_quote("TCS.NS", {"ticker": "TCS.NS", "price": 2611.5, "change_pct": 0.4, "live": True})
    q = client.get("/api/quote/TCS.NS").json()
    assert q["price"] == 2611.5 and q["stale"] is False


def test_market_and_system(client):
    m = client.get("/api/market").json()
    assert m["status"]["state"] in {"open", "pre-open", "closed"}
    s = client.get("/api/system").json()
    assert {t["ticker"] for t in s["tickers"]} >= {"TCS.NS"} and s["admin_enabled"] is False


def test_admin_requires_token(client, monkeypatch):
    assert client.post("/api/refresh/TCS.NS").status_code == 403           # admin disabled
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    assert client.post("/api/refresh/TCS.NS").status_code == 401           # missing key
    assert client.post("/api/refresh/TCS.NS", headers={"X-API-Key": "nope"}).status_code == 401
    r = client.post("/api/refresh/TCS.NS", headers={"X-API-Key": "s3cret"})
    assert r.status_code == 202 and r.json()["status"] == "queued"
    assert client.post("/api/refresh/TCS.NS", headers={"X-API-Key": "s3cret"}).json()["status"] == "already queued"
    cid = r.json()["command_id"]
    assert client.get(f"/api/commands/{cid}").json()["status"] == "queued"


def test_admin_ticker_validation(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "k")
    h = {"X-API-Key": "k"}
    assert client.post("/api/admin/tickers", json={"symbol": "rm -rf"}, headers=h).status_code == 422
    assert client.post("/api/admin/tickers", json={"symbol": "TCS.NS"}, headers=h).status_code == 409
    r = client.post("/api/admin/tickers", json={"symbol": "itc.ns"}, headers=h)
    assert r.status_code == 202 and r.json()["symbol"] == "ITC.NS"
    assert store.pending_commands("add_ticker")[0]["kind"] == "add_ticker"


def test_rate_limit_and_security_headers(client, monkeypatch):
    monkeypatch.setattr(main, "RATE_LIMIT", 5)
    codes = [client.get("/api/tickers").status_code for _ in range(7)]
    assert codes[:5] == [200] * 5 and codes[-1] == 429
    r = client.get("/api/market")
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["X-Frame-Options"] == "DENY"


def test_metrics_exposes_state(client):
    store.put_quote("TCS.NS", {"price": 1.0})
    store.job_started("news")
    store.job_finished("news", True)
    text = client.get("/metrics").text
    assert "stocksense_quote_age_seconds" in text and 'stocksense_job_ok{job="news"} 1.0' in text
    assert "stocksense_http_requests_total" in text


def test_track_record_scores_closed_sessions():
    import stockai.pipeline as pl

    base = {"ticker": "X", "pred_ret": 0.5, "pred_price": 100.5, "base_close": 100.0,
            "prob_raw": 0.6, "model_version": "v1"}
    pl.log_forecast({**base, "for_date": "2026-11-30", "made_at": "a", "status": "preliminary", "prob_up": 0.4})
    pl.log_forecast({**base, "for_date": "2026-11-30", "made_at": "b", "status": "final", "prob_up": 0.6})
    pl.log_forecast({**base, "for_date": "2026-12-01", "made_at": "c", "status": "final", "prob_up": 0.7})
    prices = pd.DataFrame({"Close": [100.0, 101.0]}, index=pd.to_datetime(["2026-11-27", "2026-11-30"]))
    tr = pl.track_record("X", prices)
    assert tr["n"] == 1 and tr["hits"] == 1          # final (P(up)=0.6) beats preliminary; closed up
    assert tr["rows"][0]["actual"] is None           # 1 Dec not closed yet


def test_admin_sync_news_queues_once(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    r = client.post("/api/admin/sync-news", headers={"X-API-Key": "s3cret"})
    assert r.status_code == 202 and r.json()["status"] == "queued"
    assert client.post("/api/admin/sync-news", headers={"X-API-Key": "s3cret"}).json()["status"] == "already queued"


def test_admin_learn_now_queues_once(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    r = client.post("/api/admin/learn-now", headers={"X-API-Key": "s3cret"})
    assert r.status_code == 202 and r.json()["status"] == "queued"
    assert client.post("/api/admin/learn-now", headers={"X-API-Key": "s3cret"}).json()["status"] == "already queued"
