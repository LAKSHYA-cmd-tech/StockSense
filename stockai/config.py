"""Project-wide settings. Change TICKERS to track different stocks."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Read KEY=VALUE lines from .env (real environment variables win)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        if value and key.strip() not in os.environ:
            os.environ[key.strip()] = value


_load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
NEWS_DIR = DATA_DIR / "news"
MODEL_DIR = ROOT / "models"
OUTPUT_DIR = ROOT / "outputs"
LOG_DIR = OUTPUT_DIR / "forecast_log"
WEB_DIST = ROOT / "web" / "dist"

for _d in (RAW_DIR, NEWS_DIR, MODEL_DIR, OUTPUT_DIR, LOG_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# NSE tickers use the ".NS" suffix on Yahoo Finance.
# "query" is what we search Google News for.
TICKERS: dict[str, dict[str, str]] = {
    "RELIANCE.NS": {"name": "Reliance Industries", "query": "Reliance Industries share"},
    "TCS.NS": {"name": "Tata Consultancy Services", "query": "TCS share"},
    "INFY.NS": {"name": "Infosys", "query": "Infosys share"},
    "HDFCBANK.NS": {"name": "HDFC Bank", "query": "HDFC Bank share"},
}

# Market-wide news (shared by all stocks) is stored under this key.
MARKET_NEWS_KEY = "MARKET"
MARKET_NEWS_QUERY = "Sensex Nifty stock market"

# Market context series: Indian index + volatility, and the overnight US session.
INDEX_SYMBOLS = {
    "nifty": "^NSEI",
    "vix": "^INDIAVIX",
    "sp500": "^GSPC",
    "nasdaq": "^IXIC",
}
US_SYMBOLS = {"^GSPC", "^IXIC"}

HISTORY_PERIOD = os.getenv("HISTORY_PERIOD", "8y")
WINDOW = int(os.getenv("WINDOW", "30"))          # trading days the LSTM looks back
EPOCHS = int(os.getenv("EPOCHS", "80"))
ENSEMBLE = int(os.getenv("ENSEMBLE", "3"))       # LSTMs averaged per variant
SEED = 42

MARKET_TZ = "Asia/Kolkata"
MARKET_OPEN = (9, 15)
MARKET_CLOSE = (15, 30)                            # NSE closes 15:30 IST
DECISION_TIME = (9, 0)                             # news up to 09:00 IST counts for that day's forecast
US_TZ = "America/New_York"
US_CLOSE = (16, 0)

# "finbert" (default) or "vader" (fast fallback, no torch needed)
SENTIMENT_ENGINE = os.getenv("SENTIMENT_ENGINE", "finbert").lower()


def ticker_name(ticker: str) -> str:
    return TICKERS.get(ticker, {}).get("name", ticker)
