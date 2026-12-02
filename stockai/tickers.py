"""The watchlist lives in the database so it can be edited from the dashboard.
On first use it is seeded from config.TICKERS."""
from __future__ import annotations

from stockai import store
from stockai.config import MARKET_NEWS_KEY, TICKERS


def _seed() -> None:
    if store.ticker_count() == 0:
        for sym, info in TICKERS.items():
            store.add_ticker(sym, info["name"], info["query"])


def active_tickers() -> dict[str, dict[str, str]]:
    _seed()
    return {r["symbol"]: {"name": r["name"], "query": r["query"]} for r in store.list_tickers()}


def news_keys() -> list[str]:
    return [*active_tickers(), MARKET_NEWS_KEY]


def ticker_name(symbol: str) -> str:
    return active_tickers().get(symbol, {}).get("name", symbol)


def query_for(key: str) -> str:
    from stockai.config import MARKET_NEWS_QUERY

    if key == MARKET_NEWS_KEY:
        return MARKET_NEWS_QUERY
    info = active_tickers().get(key)
    if info:
        return info["query"]
    return f"{key.split('.')[0]} share"
