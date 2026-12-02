"""Headline sentiment and alignment of news to forecast days.

Scores are in [-1, 1]. FinBERT (finance-tuned BERT) is the default; VADER is a
fast fallback. Scores are cached in the news CSV so each headline is scored once.

Timing rule: a forecast for trading day D is made at 09:00 IST on D (before the
09:15 open). It may use every headline published up to 09:00 IST on D. In the
feature table that information sits on row D-1 (the last completed session),
whose target is the return of day D.
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd

from stockai.config import DECISION_TIME, MARKET_TZ, SENTIMENT_ENGINE

SENT_FEATURES = ["sent_mean", "sent_pos", "sent_neg", "news_log", "sent_3d"]
MKT_SENT_FEATURES = ["mkt_sent", "mkt_3d"]
POS, NEG = 0.05, -0.05


@lru_cache(maxsize=1)
def _vader():
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
    return SentimentIntensityAnalyzer()


@lru_cache(maxsize=1)
def _finbert():
    import os
    os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
    from transformers import pipeline
    return pipeline("text-classification", model="ProsusAI/finbert", top_k=None,
                    truncation=True, device=-1)


def finbert_available() -> bool:
    try:
        import torch  # noqa: F401
        import transformers  # noqa: F401
        return True
    except ImportError:
        return False


def active_engine(engine: str | None = None) -> str:
    engine = (engine or SENTIMENT_ENGINE).lower()
    if engine == "finbert" and not finbert_available():
        return "vader"
    return engine


def label(score: float) -> str:
    if score >= POS:
        return "positive"
    if score <= NEG:
        return "negative"
    return "neutral"


def score_texts(texts: list[str], engine: str | None = None) -> tuple[np.ndarray, list[str]]:
    """Return (scores in [-1, 1], labels) for each text."""
    engine = active_engine(engine)
    texts = [str(t) for t in texts]
    if not texts:
        return np.array([], dtype=float), []
    if engine == "finbert":
        out = _finbert()(texts, batch_size=32)
        scores, labels = [], []
        for res in out:
            p = {r["label"].lower(): r["score"] for r in res}
            scores.append(p.get("positive", 0.0) - p.get("negative", 0.0))
            labels.append(max(p, key=p.get))
        return np.array(scores, dtype=float), labels
    v = _vader()
    scores = np.array([v.polarity_scores(t)["compound"] for t in texts], dtype=float)
    return scores, [label(s) for s in scores]


def score_news(news: pd.DataFrame, engine: str | None = None) -> pd.DataFrame:
    """Add `sentiment` and `label` columns, scoring only rows not scored before.

    Cached columns are `score_<engine>` / `label_<engine>`."""
    engine = active_engine(engine)
    out = news.copy()
    sc, lc = f"score_{engine}", f"label_{engine}"
    if sc not in out:
        out[sc] = np.nan
    if lc not in out:
        out[lc] = None
    todo = out[sc].isna()
    if todo.any():
        s, labs = score_texts(out.loc[todo, "title"].tolist(), engine)
        out.loc[todo, sc] = s
        out.loc[todo, lc] = labs
    out["sentiment"] = out[sc].astype(float)
    out["label"] = out[lc]
    return out


def scored_news(key: str, engine: str | None = None) -> pd.DataFrame:
    """Load headlines for a ticker (or MARKET), score new ones, persist the cache."""
    from stockai.data.fetch_news import load_news, save_news

    news = load_news(key)
    if news.empty:
        return news.assign(sentiment=pd.Series(dtype=float), label=pd.Series(dtype=object))
    scored = score_news(news, engine)
    save_news(key, scored.drop(columns=["sentiment", "label"]))
    return scored


def assign_feature_day(published: pd.Series, trading_days: pd.DatetimeIndex,
                       next_day: pd.Timestamp | None = None) -> pd.Series:
    """Map each headline to the feature row (last completed session) of the
    forecast it can inform.

    The forecast for session D is made at 09:00 IST on D. A headline published at
    time t belongs to the first session D with D 09:00 >= t, and is stored on the
    row of the session before D. `next_day` is the upcoming session after the last
    row, so overnight news counts toward tomorrow's forecast. Headlines that fall
    outside the known range get NaT.
    """
    days = pd.DatetimeIndex(trading_days).sort_values()
    sessions = days if next_day is None else days.append(pd.DatetimeIndex([next_day]))
    decision = sessions + pd.Timedelta(hours=DECISION_TIME[0], minutes=DECISION_TIME[1])
    t = (pd.to_datetime(published, utc=True).dt.tz_convert(MARKET_TZ)
         .dt.tz_localize(None))
    pos = decision.searchsorted(t.values, side="left")
    mapped = [sessions[p - 1] if 0 < p < len(sessions) else pd.NaT for p in pos]
    return pd.Series(mapped, index=published.index, dtype="datetime64[ns]")


def daily_sentiment(scored: pd.DataFrame, trading_days: pd.DatetimeIndex,
                    next_day: pd.Timestamp | None = None) -> pd.DataFrame:
    """Per feature-row stock sentiment: mean score, share positive/negative,
    log(1 + headline count), 3-row count-weighted mean, plus raw count."""
    idx = pd.DatetimeIndex(trading_days)
    base = pd.DataFrame(0.0, index=idx, columns=SENT_FEATURES + ["news_count"])
    if scored is None or scored.empty:
        return base
    tmp = scored.copy()
    tmp["day"] = assign_feature_day(tmp["published"], idx, next_day)
    tmp = tmp.dropna(subset=["day"])
    if tmp.empty:
        return base
    tmp["is_pos"] = (tmp["label"] == "positive").astype(float)
    tmp["is_neg"] = (tmp["label"] == "negative").astype(float)
    agg = tmp.groupby("day").agg(sent_mean=("sentiment", "mean"), sent_sum=("sentiment", "sum"),
                                 sent_pos=("is_pos", "mean"), sent_neg=("is_neg", "mean"),
                                 news_count=("sentiment", "size"))
    agg = agg.reindex(idx).fillna(0.0)
    base["sent_mean"] = agg["sent_mean"]
    base["sent_pos"] = agg["sent_pos"]
    base["sent_neg"] = agg["sent_neg"]
    base["news_count"] = agg["news_count"]
    base["news_log"] = np.log1p(agg["news_count"])
    s3 = agg["sent_sum"].rolling(3, min_periods=1).sum()
    c3 = agg["news_count"].rolling(3, min_periods=1).sum()
    base["sent_3d"] = (s3 / c3.replace(0, np.nan)).fillna(0.0)
    return base


def market_sentiment(scored: pd.DataFrame, trading_days: pd.DatetimeIndex,
                     next_day: pd.Timestamp | None = None) -> pd.DataFrame:
    d = daily_sentiment(scored, trading_days, next_day)
    return pd.DataFrame({"mkt_sent": d["sent_mean"], "mkt_3d": d["sent_3d"]}, index=d.index)
