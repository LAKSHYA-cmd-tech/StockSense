"""Forecast job: prices + market + news -> FinBERT sentiment -> live LSTM ensemble
(calibrated) -> forecast output + forecast log, all stored in the database.

Forecast timing (all IST):
  ~16:00 after the NSE close  -> PRELIMINARY forecast for the next session
                                 (the US session hasn't closed yet)
  ~08:40 before the next open -> FINAL forecast (includes the overnight US
                                 session and news up to 09:00)
  during the session          -> the final forecast is tracked against the live price

    python -m stockai.pipeline                 # all tickers (trains if no live model)
    python -m stockai.pipeline --retrain       # retrain + promotion gate, then forecast
    python -m stockai.pipeline --bootstrap-news 24
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone

import joblib
import numpy as np
import pandas as pd

from stockai import logs, registry, store
from stockai.config import DECISION_TIME, MARKET_NEWS_KEY, MARKET_TZ, WINDOW
from stockai.data.fetch_news import bootstrap, collect
from stockai.data.fetch_prices import fetch_daily, load_daily
from stockai.features.market import load_market, us_session_for
from stockai.features.sentiment import daily_sentiment, label, scored_news
from stockai.market_calendar import market_status, next_session
from stockai.models.dataset import latest_window
from stockai.models.evaluate import apply_calibrator
from stockai.models.train import MODEL_LABELS, build_ticker_frame, train_all
from stockai.tickers import active_tickers, ticker_name

log = logs.get(__name__)
_MODEL_CACHE: dict[str, tuple] = {}


def _num(x, nd=4):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) or math.isinf(x) else round(x, nd)


def _now_ist() -> pd.Timestamp:
    return pd.Timestamp.now(tz=MARKET_TZ).tz_localize(None)


def models_ready() -> bool:
    d = registry.current_dir()
    return bool(d and list(d.glob("model_*.keras")))


def load_live_model() -> tuple[str, list, object, object, dict]:
    """(version, models, scaler, calibrator, meta) of the live registry version, cached."""
    from stockai.models.lstm import load_lstm

    v = registry.current_version()
    if v is None:
        raise RuntimeError("no live model - run: python -m stockai.pipeline --retrain")
    cached = _MODEL_CACHE.get("live")
    if cached and cached[0] == v:
        return cached
    d = registry.version_dir(v)
    models = [load_lstm(f) for f in sorted(d.glob("model_*.keras"))]
    cal = joblib.load(d / "calibrator.joblib") if (d / "calibrator.joblib").exists() else None
    bundle = (v, models, joblib.load(d / "scaler.joblib"), cal, registry.load_meta(v))
    _MODEL_CACHE["live"] = bundle
    log.info("loaded live model %s (%d LSTMs)", v, len(models))
    return bundle


def confidence(prob_up: float) -> str:
    d = abs(prob_up - 0.5)
    return "high" if d >= 0.10 else "medium" if d >= 0.05 else "low"


# ───────────── forecast log / live track record ─────────────
def log_forecast(row: dict) -> None:
    store.upsert_forecast(row)


def track_record(ticker: str, prices: pd.DataFrame) -> dict:
    """Score logged forecasts whose session has closed (final preferred)."""
    empty = {"n": 0, "hits": 0, "accuracy": None, "mae": None, "rows": []}
    log_df = store.load_forecasts(ticker)
    if log_df.empty:
        return empty
    log_df["rank"] = (log_df["status"] == "final").astype(int)
    best = log_df.sort_values(["for_date", "rank", "made_at"]).groupby("for_date").tail(1)
    close = prices["Close"]
    rows = []
    for r in best.itertuples():
        d = pd.Timestamp(r.for_date)
        base = {"for_date": r.for_date, "status": r.status, "pred_price": _num(r.pred_price, 2),
                "prob_up": _num(r.prob_up, 3), "model_version": r.model_version}
        if d not in close.index:
            rows.append({**base, "actual": None, "hit": None})
            continue
        actual = float(close.loc[d])
        rows.append({**base, "actual": _num(actual, 2),
                     "hit": bool((r.prob_up >= 0.5) == (actual >= float(r.base_close))),
                     "abs_err": _num(abs(actual - r.pred_price), 2)})
    done = [r for r in rows if r["hit"] is not None]
    return {
        "n": len(done),
        "hits": sum(r["hit"] for r in done),
        "accuracy": _num(100 * sum(r["hit"] for r in done) / len(done), 1) if done else None,
        "mae": _num(np.mean([r["abs_err"] for r in done]), 2) if done else None,
        "rows": rows[-30:][::-1],
    }


def overall_track_record(last_n: int = 60) -> dict:
    """Live direction accuracy over the most recent scored forecasts, all stocks."""
    results = []
    for t in active_tickers():
        try:
            tr = track_record(t, load_daily(t))
        except FileNotFoundError:
            continue
        results += [r for r in tr["rows"] if r["hit"] is not None]
    results = sorted(results, key=lambda r: r["for_date"])[-last_n:]
    n = len(results)
    return {"n": n, "accuracy": round(100 * sum(r["hit"] for r in results) / n, 1) if n else None}


# ───────────── output sections ─────────────
def _sentiment_block(sent: pd.DataFrame, engine: str) -> dict:
    latest = sent.iloc[-1]                     # news since the last close (feeds the next forecast)
    recent = sent.iloc[-5:]
    week_count = int(recent["news_count"].sum())
    week = (float((recent["sent_mean"] * recent["news_count"]).sum() / week_count)
            if week_count else 0.0)
    return {
        "latest": _num(latest["sent_mean"], 3),
        "latest_count": int(latest["news_count"]),
        "latest_label": label(float(latest["sent_mean"])) if latest["news_count"] else "no news",
        "latest_pos": _num(latest["sent_pos"], 3),
        "latest_neg": _num(latest["sent_neg"], 3),
        "week": _num(week, 3),
        "week_count": week_count,
        "week_label": label(week) if week_count else "no news",
        "engine": engine,
    }


def _news_list(scored: pd.DataFrame, n: int = 60) -> list[dict]:
    if scored.empty:
        return []
    out = scored.sort_values("published", ascending=False).head(n)
    return [{
        "published": r.published.isoformat(), "title": r.title,
        "source": r.source if isinstance(r.source, str) else "",
        "link": r.link if isinstance(r.link, str) else "",
        "sentiment": _num(r.sentiment, 3), "label": r.label,
    } for r in out.itertuples()]


def _market_block(market_data: dict) -> dict:
    out = {}
    for key, df in market_data.items():
        if df is None or df.empty or len(df) < 2:
            continue
        c = df["Close"]
        out[key] = {"date": c.index[-1].strftime("%Y-%m-%d"), "close": _num(c.iloc[-1], 2),
                    "change_pct": _num((c.iloc[-1] / c.iloc[-2] - 1) * 100, 2)}
    return out


def _model_block(meta: dict, ticker: str) -> dict:
    pt = meta.get("per_ticker", {}).get(ticker)
    return {
        "version": meta["version"], "trained_at": meta["trained_at"], "window": meta["window"],
        "ensemble": meta["ensemble"], "n_train": meta["n_train"], "features": meta["features"],
        "labels": meta["labels"], "live_model": meta["live_key"], "evaluation": meta["evaluation"],
        "test_start": meta["test_start"], "test_end": meta["test_end"],
        "pooled_metrics": meta["pooled_metrics"], "comparisons": meta.get("comparisons", {}),
        "reliability": meta.get("reliability", {}),
        "metrics": pt["metrics"] if pt else meta["pooled_metrics"],
        "n_test": pt["n_test"] if pt else None,
        "days_with_news": pt["days_with_news"] if pt else None,
        "test_days_with_news": pt["test_days_with_news"] if pt else None,
        "in_evaluation": bool(pt),
    }


# ───────────── main job ─────────────
def run_ticker(ticker: str, collect_news: bool = True, market_data: dict | None = None,
               fresh: bool = False) -> dict:
    """Forecast one ticker. `fresh=True` means prices/news were refreshed by the caller."""
    prices = fetch_daily(ticker, use_cache=fresh)
    if collect_news and not fresh:
        log.info("%s: +%d headlines", ticker, collect(ticker))
    market_data = market_data if market_data is not None else load_market(use_cache=fresh)
    if not models_ready():
        log.warning("no live model yet - training (this takes a while) ...")
        train_all(refresh_prices=False, market_data=market_data)

    version, models, scaler, calibrator, meta = load_live_model()
    frame = build_ticker_frame(ticker, refresh_prices=False, market_data=market_data)
    X = latest_window(frame, meta["features"], meta.get("window", WINDOW), scaler)
    from stockai.models.lstm import predict
    r, p = predict(models, X)
    pred_ret, prob_raw = float(r[0]), float(p[0])
    prob_up = float(apply_calibrator(calibrator, [prob_raw])[0])

    last_date = prices.index[-1]
    for_date = next_session(last_date)
    last_close = float(prices["Close"].iloc[-1])
    prev_close = float(prices["Close"].iloc[-2])
    pred_price = last_close * (1 + pred_ret / 100)
    us_date = us_session_for(last_date, market_data)
    now = _now_ist()
    cutoff = for_date + pd.Timedelta(hours=DECISION_TIME[0], minutes=DECISION_TIME[1])
    us_fresh = us_date is not None and us_date >= last_date
    status = "final" if (us_fresh and now >= cutoff - pd.Timedelta(hours=1)) or now >= cutoff else "preliminary"
    made_at = datetime.now(timezone.utc).isoformat()

    log_forecast({"ticker": ticker, "for_date": for_date.strftime("%Y-%m-%d"), "made_at": made_at,
                  "status": status, "pred_ret": round(pred_ret, 4), "prob_up": round(prob_up, 4),
                  "prob_raw": round(prob_raw, 4), "pred_price": round(pred_price, 2),
                  "base_close": round(last_close, 2), "model_version": version})

    scored = scored_news(ticker)
    sent = frame[["sent_mean", "sent_pos", "sent_neg", "news_count"]]
    hist = frame.iloc[-365:]
    history = [{
        "date": d.strftime("%Y-%m-%d"), "open": _num(row.Open, 2), "high": _num(row.High, 2),
        "low": _num(row.Low, 2), "close": _num(row.Close, 2), "volume": int(row.Volume),
        "sma20": _num(row.sma20, 2), "rsi": _num(row.rsi, 1),
        "sentiment": _num(row.sent_mean, 3), "news_count": int(row.news_count),
    } for d, row in hist.iterrows()]

    test_file = registry.version_dir(version) / "test" / f"{ticker}.csv"
    test_series = []
    if test_file.exists():
        test_df = pd.read_csv(test_file)
        keys = [k for k in MODEL_LABELS if f"{k}_price" in test_df and k != "lstm_full_cal"]
        test_series = [{"date": row["date"], "actual": _num(row["actual_price"], 2),
                        **{k: _num(row[f"{k}_price"], 2) for k in keys}}
                       for _, row in test_df.iterrows()]

    result = {
        "ticker": ticker,
        "name": ticker_name(ticker),
        "updated_at": made_at,
        "last_date": last_date.strftime("%Y-%m-%d"),
        "last_close": _num(last_close, 2),
        "prev_close": _num(prev_close, 2),
        "change_pct": _num((last_close / prev_close - 1) * 100, 2),
        "prediction": {
            "for_date": for_date.strftime("%Y-%m-%d"),
            "return_pct": _num(pred_ret, 3),
            "price": _num(pred_price, 2),
            "prob_up": _num(prob_up, 3),
            "prob_raw": _num(prob_raw, 3),
            "direction": "up" if prob_up >= 0.5 else "down",
            "confidence": confidence(prob_up),
            "status": status,
            "made_at": made_at,
            "us_session": us_date.strftime("%Y-%m-%d") if us_date is not None else None,
            "news_cutoff": cutoff.tz_localize(MARKET_TZ).isoformat(),
            "model": MODEL_LABELS[meta["live_key"]],
            "model_version": version,
        },
        "sentiment": _sentiment_block(sent, meta.get("sentiment_engine", "finbert")),
        "market": _market_block(market_data),
        "market_status": market_status(),
        "model": _model_block(meta, ticker),
        "track_record": track_record(ticker, prices),
        "history": history,
        "test_series": test_series,
        "news": _news_list(scored),
    }
    store.put_output(ticker, result)
    log.info("%s: %s forecast for %s: %.2f (%+.2f%%), P(up)=%.2f [raw %.2f, %s]", ticker, status,
             result["prediction"]["for_date"], pred_price, pred_ret, prob_up, prob_raw, version)
    return result


def refresh_news(ticker: str) -> int:
    """Light job (no TensorFlow): collect + score headlines, update the news and
    sentiment sections of the existing output."""
    added = collect(ticker)
    scored = scored_news(ticker)
    data = store.get_output(ticker)
    if data is None:
        return added
    prices = load_daily(ticker)
    sent = daily_sentiment(scored, prices.index, next_session(prices.index[-1]))
    data["news"] = _news_list(scored)
    data["sentiment"] = _sentiment_block(sent, data.get("sentiment", {}).get("engine", "finbert"))
    data["news_updated_at"] = datetime.now(timezone.utc).isoformat()
    store.put_output(ticker, data)
    return added


def refresh_all_news() -> dict:
    from stockai.data.fetch_news import prune_irrelevant_news

    prune_irrelevant_news()
    mkt_added = collect(MARKET_NEWS_KEY)
    out = {MARKET_NEWS_KEY: mkt_added}
    scored_news(MARKET_NEWS_KEY)
    tickers = list(active_tickers())
    updated = []
    for t in tickers:
        try:
            added = refresh_news(t)
            out[t] = added
            if added > 0 or mkt_added > 0:
                updated.append(t)
        except Exception as exc:
            log.exception("%s: news refresh failed: %r", t, exc)
    # Instantly update forecasts for tickers impacted by fresh headlines
    if updated:
        market_data = load_market(use_cache=True)
        for t in updated:
            try:
                run_ticker(t, collect_news=False, market_data=market_data, fresh=True)
            except Exception as exc:
                log.warning("%s: instant post-news forecast failed: %s", t, exc)
    return out


def run_continuous_learn() -> dict:
    """Incrementally update live LSTM weights on latest sessions and push fresh forecasts."""
    from stockai.models.train import continuous_update

    market_data = load_market(use_cache=False)
    for t in active_tickers():
        fetch_daily(t, use_cache=False)
    res = continuous_update(refresh_prices=False, market_data=market_data)
    if res.get("promoted"):
        forecasts = run_all(collect_news=False)
        res["forecasts"] = forecasts
    return res


def run_all(tickers=None, collect_news: bool = True, retrain: bool = False,
            epochs: int | None = None) -> dict:
    """Refresh inputs once, (re)train if asked, forecast every ticker.
    Returns {ticker: 'ok' | error message}."""
    tickers = list(tickers or active_tickers())
    if collect_news:
        log.info("market news: +%d headlines", collect(MARKET_NEWS_KEY))
    for t in tickers:
        fetch_daily(t, use_cache=False)
        if collect_news:
            log.info("%s: +%d headlines", t, collect(t))
    market_data = load_market(use_cache=False)
    if retrain or not models_ready():
        kw = {"epochs": epochs} if epochs else {}
        res = train_all(refresh_prices=False, market_data=market_data, **kw)
        log.info("training: %s %s (%s)", res["version"],
                 "promoted" if res["promoted"] else "kept previous model", res["reason"])
    results = {}
    for t in tickers:
        try:
            run_ticker(t, market_data=market_data, fresh=True)
            results[t] = "ok"
        except Exception as exc:  # keep going for the other tickers
            log.exception("%s: forecast FAILED: %r", t, exc)
            results[t] = repr(exc)
    return results


if __name__ == "__main__":
    import argparse

    from stockai.tickers import news_keys

    p = argparse.ArgumentParser(description="Run the forecast pipeline")
    p.add_argument("--tickers", nargs="*", default=None)
    p.add_argument("--retrain", action="store_true")
    p.add_argument("--continuous", action="store_true")
    p.add_argument("--epochs", type=int, default=None)
    p.add_argument("--no-news", action="store_true")
    p.add_argument("--bootstrap-news", type=int, default=0, metavar="MONTHS",
                   help="backfill N months of headlines (stocks + market) before running")
    a = p.parse_args()
    if a.continuous:
        print(json.dumps(run_continuous_learn(), indent=2))
        raise SystemExit(0)
    if a.bootstrap_news:
        for t in (a.tickers or news_keys()):
            log.info("%s: backfilled +%d headlines", t, bootstrap(t, a.bootstrap_news))
        if a.tickers:
            bootstrap(MARKET_NEWS_KEY, a.bootstrap_news)
    print(json.dumps(run_all(a.tickers, collect_news=not a.no_news, retrain=a.retrain,
                             epochs=a.epochs), indent=2))
