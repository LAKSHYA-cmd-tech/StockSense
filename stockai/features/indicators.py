"""Technical indicators. All features are scale-free (%, ratios) so the model
works the same for a ₹300 stock and a ₹3000 stock."""
from __future__ import annotations

import numpy as np
import pandas as pd

PRICE_FEATURES = [
    "ret", "log_vol", "sma20_gap", "sma50_gap", "rsi",
    "macd", "macd_hist", "volatility", "hl_range",
]


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.fillna(100.0).where(delta.notna())


def add_indicators(prices: pd.DataFrame) -> pd.DataFrame:
    df = prices.copy()
    c = df["Close"]
    df["ret"] = c.pct_change() * 100
    df["log_vol"] = np.log1p(df["Volume"])
    df["sma20"] = c.rolling(20).mean()
    df["sma20_gap"] = (c / df["sma20"] - 1) * 100
    df["sma50_gap"] = (c / c.rolling(50).mean() - 1) * 100
    df["rsi"] = rsi(c)
    ema12 = c.ewm(span=12, adjust=False).mean()
    ema26 = c.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    signal = macd.ewm(span=9, adjust=False).mean()
    df["macd"] = macd / c * 100
    df["macd_hist"] = (macd - signal) / c * 100
    df["volatility"] = df["ret"].rolling(20).std()
    df["hl_range"] = (df["High"] - df["Low"]) / c * 100
    return df
