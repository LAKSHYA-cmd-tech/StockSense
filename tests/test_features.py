import numpy as np
import pandas as pd

from stockai.features.indicators import PRICE_FEATURES, add_indicators
from stockai.features.market import MARKET_FEATURES, market_features
from stockai.features.sentiment import assign_feature_day, daily_sentiment, label, score_texts
from stockai.market_calendar import market_status, next_session


def test_indicators_exist_and_rsi_in_range(prices):
    f = add_indicators(prices)
    for col in PRICE_FEATURES:
        assert col in f
    rsi = f["rsi"].dropna()
    assert ((rsi >= 0) & (rsi <= 100)).all()


def test_indicators_do_not_look_ahead(prices):
    """Values up to day t must not change when later days are added."""
    short = add_indicators(prices.iloc[:300])
    full = add_indicators(prices)
    pd.testing.assert_frame_equal(short[PRICE_FEATURES], full[PRICE_FEATURES].iloc[:300])


def test_incomplete_bar_dropped_only_during_market_hours():
    from stockai.data.fetch_prices import drop_incomplete_bar

    df = pd.DataFrame({"Close": [1.0, 2.0]}, index=pd.to_datetime(["2026-11-30", "2026-12-01"]))
    during = pd.Timestamp("2026-12-01 11:00", tz="Asia/Kolkata")
    after = pd.Timestamp("2026-12-01 16:00", tz="Asia/Kolkata")
    assert len(drop_incomplete_bar(df, during)) == 1
    assert len(drop_incomplete_bar(df, after)) == 2
    # US index: 23:00 IST is 12:30 New York, so the US bar for that date is still open
    us_open = pd.Timestamp("2026-12-01 23:00", tz="Asia/Kolkata")
    assert len(drop_incomplete_bar(df, us_open, tz="America/New_York", close=(16, 0))) == 1


def test_vader_scores_have_expected_sign():
    (pos, neg), labels = score_texts(["Profit soars, shares hit record high",
                                      "Shares crash after fraud allegations and huge losses"], engine="vader")
    assert pos > 0.05 and neg < -0.05
    assert labels == ["positive", "negative"]
    assert label(0.0) == "neutral"


def test_news_assigned_by_0900_decision_time():
    days = pd.bdate_range("2026-11-23", "2026-12-04")      # Mon 23 Nov .. Fri 4 Dec
    published = pd.Series(pd.to_datetime([
        "2026-11-24 02:00:00+00:00",   # Tue 07:30 IST -> Tue forecast -> row Mon 23
        "2026-11-24 05:00:00+00:00",   # Tue 10:30 IST -> Wed forecast -> row Tue 24
        "2026-11-28 06:00:00+00:00",   # Saturday      -> Mon forecast -> row Fri 27
        "2026-12-04 05:00:00+00:00",   # Fri 10:30 IST -> next session's forecast -> row Fri 4
        "2026-11-20 05:00:00+00:00",   # before the data starts -> NaT
    ]))
    got = assign_feature_day(published, days, next_day=pd.Timestamp("2026-12-07"))
    assert got.iloc[0] == pd.Timestamp("2026-11-23")
    assert got.iloc[1] == pd.Timestamp("2026-11-24")
    assert got.iloc[2] == pd.Timestamp("2026-11-27")
    assert got.iloc[3] == pd.Timestamp("2026-12-04")
    assert pd.isna(got.iloc[4])
    # without knowing the next session, news after the last 09:00 cut-off is dropped
    assert pd.isna(assign_feature_day(published, days).iloc[3])


def test_daily_sentiment_features():
    days = pd.bdate_range("2026-11-23", periods=5)
    scored = pd.DataFrame({
        "published": pd.to_datetime(["2026-11-24 05:00:00+00:00", "2026-11-24 06:00:00+00:00",
                                     "2026-11-25 05:00:00+00:00"]),
        "sentiment": [0.6, -0.2, 0.4],
        "label": ["positive", "negative", "positive"],
    })
    d = daily_sentiment(scored, days)
    assert np.isclose(d.loc["2026-11-24", "sent_mean"], 0.2)
    assert d.loc["2026-11-24", "news_count"] == 2
    assert np.isclose(d.loc["2026-11-24", "sent_pos"], 0.5)
    assert np.isclose(d.loc["2026-11-24", "news_log"], np.log1p(2))
    assert np.isclose(d.loc["2026-11-25", "sent_3d"], (0.6 - 0.2 + 0.4) / 3)
    assert d.loc["2026-11-23", "news_count"] == 0 and d.loc["2026-11-23", "sent_mean"] == 0


def test_us_session_aligned_to_same_or_earlier_date():
    days = pd.DatetimeIndex(["2026-11-25", "2026-11-26", "2026-11-27"])
    us = pd.DataFrame({"Close": [100.0, 102.0, 101.0]},
                      index=pd.DatetimeIndex(["2026-11-24", "2026-11-25", "2026-11-27"]))  # 26th = US holiday
    f = market_features(days, {"sp500": us})
    assert list(f.columns) == MARKET_FEATURES
    assert np.isclose(f.loc["2026-11-25", "sp500_ret"], 2.0)
    assert np.isclose(f.loc["2026-11-26", "sp500_ret"], 2.0)       # holiday: last available session
    assert np.isclose(f.loc["2026-11-27", "sp500_ret"], (101 / 102 - 1) * 100)
    assert (f["nifty_ret"] == 0).all()                              # missing series -> 0


def test_calendar_and_market_status():
    assert next_session("2026-11-27") == pd.Timestamp("2026-11-30")  # Fri -> Mon
    tz = "Asia/Kolkata"
    assert market_status(pd.Timestamp("2026-12-01 11:00", tz=tz))["state"] == "open"
    assert market_status(pd.Timestamp("2026-12-01 09:05", tz=tz))["state"] == "pre-open"
    closed = market_status(pd.Timestamp("2026-12-01 16:00", tz=tz))
    assert closed["state"] == "closed" and closed["next_change"].startswith("2026-12-02T09:15")


def test_news_relevance_filter(tmp_path, monkeypatch):
    from stockai import store
    from stockai.data.fetch_news import is_relevant_headline

    store.configure(f"sqlite:///{(tmp_path / 'n.db').as_posix()}")
    assert is_relevant_headline("RELIANCE.NS", "Reliance Industries Q3 profit rises 12%")
    assert not is_relevant_headline("RELIANCE.NS", "Reliance Power shares jump 5% today")
    assert not is_relevant_headline("RELIANCE.NS", "Reliance, Inc. (RS) Stock Price, News, Quote")
    assert not is_relevant_headline("RELIANCE.NS", "MTAR Technologies wins new aerospace order")
    assert is_relevant_headline("TCS.NS", "TCS bags multi-year cloud deal in Europe")
    assert not is_relevant_headline("TCS.NS", "Tata Motors EV sales surge")
    assert not is_relevant_headline("TCS.NS", "How to claim a 1% TCS refund on vehicles")
    assert not is_relevant_headline("TCS.NS", "Tecsys Inc. (TCS.TO) Stock Price")
    assert is_relevant_headline("MARKET", "Nifty 50 hits fresh record high")
