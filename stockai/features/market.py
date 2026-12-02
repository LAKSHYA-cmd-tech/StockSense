"""Market-wide context features.

Row d (an NSE session) gets:
  nifty_ret, nifty_gap20   Nifty 50 return and distance from its 20-day average on d
  vix, vix_chg             India VIX level and % change on d
  sp500_ret, nasdaq_ret    the latest US session dated <= d. It closes at
                           ~02:00 IST on d+1, before the 09:00 forecast for d+1.
"""
from __future__ import annotations

import pandas as pd

from stockai.config import INDEX_SYMBOLS

MARKET_FEATURES = ["nifty_ret", "nifty_gap20", "vix", "vix_chg", "sp500_ret", "nasdaq_ret"]


def load_market(use_cache: bool = True) -> dict[str, pd.DataFrame]:
    from stockai.data.fetch_prices import fetch_daily

    data = {}
    for key, sym in INDEX_SYMBOLS.items():
        try:
            data[key] = fetch_daily(sym, use_cache=use_cache)
        except Exception as exc:
            print(f"[market] {sym} unavailable ({exc}); feature set to 0")
            data[key] = pd.DataFrame(columns=["Close"])
    return data


def _aligned(series: pd.Series, days: pd.DatetimeIndex) -> pd.Series:
    """Last value dated on or before each day."""
    s = series.dropna().sort_index()
    if s.empty:
        return pd.Series(0.0, index=days)
    return s.reindex(days, method="ffill")


def market_features(days: pd.DatetimeIndex, data: dict[str, pd.DataFrame]) -> pd.DataFrame:
    days = pd.DatetimeIndex(days)
    out = pd.DataFrame(index=days)
    nifty = data.get("nifty", pd.DataFrame())
    if not nifty.empty:
        c = nifty["Close"]
        out["nifty_ret"] = _aligned(c.pct_change() * 100, days)
        out["nifty_gap20"] = _aligned((c / c.rolling(20).mean() - 1) * 100, days)
    vix = data.get("vix", pd.DataFrame())
    if not vix.empty:
        out["vix"] = _aligned(vix["Close"], days)
        out["vix_chg"] = _aligned(vix["Close"].pct_change() * 100, days)
    for key in ("sp500", "nasdaq"):
        us = data.get(key, pd.DataFrame())
        if not us.empty:
            out[f"{key}_ret"] = _aligned(us["Close"].pct_change() * 100, days)
    for col in MARKET_FEATURES:
        if col not in out:
            out[col] = 0.0
    return out[MARKET_FEATURES]


def us_session_for(day: pd.Timestamp, data: dict[str, pd.DataFrame]) -> pd.Timestamp | None:
    """Date of the latest finished US session available on or before `day`."""
    us = data.get("sp500", pd.DataFrame())
    if us.empty:
        return None
    dates = us.index[us.index <= pd.Timestamp(day)]
    return dates[-1] if len(dates) else None
