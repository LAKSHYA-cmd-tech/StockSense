import time

import pandas as pd
import pytest

from stockai import alerts, store
from stockai.data.fetch_prices import validate_prices
from stockai.tickers import active_tickers, news_keys


def test_prices_round_trip(prices):
    store.replace_prices("TCS.NS", prices)
    back = store.load_prices("TCS.NS")
    assert len(back) == len(prices)
    assert list(back.columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert abs(back["Close"].iloc[-1] - prices["Close"].iloc[-1]) < 1e-9
    store.replace_prices("TCS.NS", prices.iloc[:10])        # replace, not append
    assert len(store.load_prices("TCS.NS")) == 10


def test_news_replace_dedupes_and_keeps_scores():
    df = pd.DataFrame({
        "published": pd.to_datetime(["2026-11-01T05:00:00Z", "2026-11-02T05:00:00Z", "2026-11-02T06:00:00Z"]),
        "title": ["A rises", "B falls", "A rises"], "source": ["x", "y", "z"], "link": ["", "", ""],
        "score_finbert": [0.8, -0.7, None], "label_finbert": ["positive", "negative", None],
    })
    store.replace_news("TCS.NS", df)
    back = store.load_news("TCS.NS")
    assert len(back) == 2 and back["score_finbert"].iloc[0] == 0.8
    assert str(back["published"].dt.tz) == "UTC"
    assert store.news_count("TCS.NS") == 2 and store.news_count("INFY.NS") == 0


def test_forecast_upsert_is_unique_per_session_and_status():
    row = {"ticker": "TCS.NS", "for_date": "2026-12-02", "made_at": "a", "status": "preliminary",
           "pred_ret": 0.1, "prob_up": 0.55, "prob_raw": 0.6, "pred_price": 1.0, "base_close": 1.0,
           "model_version": "v1"}
    store.upsert_forecast(row)
    store.upsert_forecast({**row, "made_at": "b", "prob_up": 0.52})
    store.upsert_forecast({**row, "status": "final", "made_at": "c"})
    log = store.load_forecasts("TCS.NS")
    assert len(log) == 2
    assert log.loc[log["status"] == "preliminary", "prob_up"].iloc[0] == 0.52


def test_command_queue_claims_each_command_once():
    a = store.enqueue("refresh", {"ticker": "TCS.NS"})
    store.enqueue("retrain")
    first = store.claim_next()
    assert first["id"] == a and first["payload"] == {"ticker": "TCS.NS"}
    second = store.claim_next()
    assert second["kind"] == "retrain"
    assert store.claim_next() is None
    store.finish_command(a, True, "done")
    assert store.get_command(a)["status"] == "done"
    assert [c["kind"] for c in store.pending_commands()] == ["retrain"]


def test_jobs_and_quotes():
    store.job_started("news")
    store.job_finished("news", False, "boom")
    j = {r["name"]: r for r in store.all_jobs()}["news"]
    assert j["status"] == "error" and j["message"] == "boom" and j["seconds"] >= 0
    store.put_quote("TCS.NS", {"price": 1.0})
    store.put_quote("TCS.NS", {"price": 2.0})
    data, at = store.get_quote("TCS.NS")
    assert data["price"] == 2.0 and time.time() - at < 5


def test_watchlist_seeds_from_config_and_can_change():
    assert "TCS.NS" in active_tickers()
    store.add_ticker("ITC.NS", "ITC", "ITC share")
    assert "ITC.NS" in active_tickers() and "ITC.NS" in news_keys()
    store.disable_ticker("ITC.NS")
    assert "ITC.NS" not in active_tickers()


def test_alerts_are_deduplicated_and_sent_to_webhook(monkeypatch):
    sent = []

    class Ok:
        def raise_for_status(self):
            pass

    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://example.invalid/hook")
    monkeypatch.setattr(alerts.requests, "post", lambda url, json, timeout: sent.append(json) or Ok())
    assert alerts.send("job:news", "news failed", cooldown=3600) is True
    assert alerts.send("job:news", "news failed again", cooldown=3600) is False   # within cooldown
    assert len(sent) == 1 and "news failed" in sent[0]["text"]


def test_bad_price_downloads_are_rejected(prices):
    validate_prices("TCS.NS", prices)
    broken = prices.copy()
    broken.iloc[200, broken.columns.get_loc("Close")] *= 3
    with pytest.raises(ValueError):
        validate_prices("TCS.NS", broken)
