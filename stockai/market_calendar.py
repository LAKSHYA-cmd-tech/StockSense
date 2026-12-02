"""NSE trading calendar and market status.

Uses the `exchange_calendars` XBOM calendar (BSE and NSE share holidays).
Falls back to Monday-Friday if the package or its data is unavailable.
"""
from __future__ import annotations

from functools import lru_cache

import pandas as pd

from stockai.config import DECISION_TIME, MARKET_CLOSE, MARKET_OPEN, MARKET_TZ


@lru_cache(maxsize=1)
def _calendar():
    try:
        import exchange_calendars as xcals
        return xcals.get_calendar("XBOM")
    except Exception:
        return None


def is_session(day) -> bool:
    day = pd.Timestamp(day).normalize()
    cal = _calendar()
    if cal is not None:
        try:
            return bool(cal.is_session(day))
        except Exception:  # noqa: S110 - date outside the calendar's range: use Mon-Fri
            pass
    return day.dayofweek < 5


def next_session(day) -> pd.Timestamp:
    """First trading day strictly after `day`."""
    d = pd.Timestamp(day).normalize() + pd.Timedelta(days=1)
    for _ in range(15):
        if is_session(d):
            return d
        d += pd.Timedelta(days=1)
    return d


def _at(day: pd.Timestamp, hm: tuple[int, int]) -> pd.Timestamp:
    return pd.Timestamp(day).normalize() + pd.Timedelta(hours=hm[0], minutes=hm[1])


def market_status(now: pd.Timestamp | None = None) -> dict:
    """Current NSE state plus the next open/close times (IST, ISO strings)."""
    now = now if now is not None else pd.Timestamp.now(tz=MARKET_TZ)
    local = now.tz_convert(MARKET_TZ).tz_localize(None) if now.tzinfo else now
    today = local.normalize()
    session_today = is_session(today)
    open_t, close_t = _at(today, MARKET_OPEN), _at(today, MARKET_CLOSE)

    if session_today and open_t <= local < close_t:
        state, label = "open", "Market open"
        next_change = close_t
    elif session_today and _at(today, DECISION_TIME) <= local < open_t:
        state, label = "pre-open", "Pre-open"
        next_change = open_t
    else:
        state = "closed"
        label = "Market closed" if session_today or today.dayofweek < 5 else "Weekend"
        if session_today and local < open_t:
            nxt = today
        else:
            nxt = next_session(today)
        if not session_today and today.dayofweek < 5:
            label = "Market holiday"
        next_change = _at(nxt, MARKET_OPEN)

    tz = lambda t: t.tz_localize(MARKET_TZ).isoformat()  # noqa: E731
    return {
        "state": state,
        "label": label,
        "now": tz(local),
        "next_change": tz(next_change),
        "is_trading_day": session_today,
    }
