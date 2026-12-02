"""Worker service: every scheduled and heavy job. The API never touches
TensorFlow, FinBERT or Yahoo; it only reads what this process writes to the DB.

    python -m stockai.worker

Jobs (IST):
  quotes        every 15 s while the market is open (60 s otherwise)
  commands      every 3 s: refresh / add ticker / remove ticker / retrain requests from the API
  news          every 15 min: collect + FinBERT-score headlines
  final         Mon-Fri 08:40 on trading days: final forecast
  preliminary   Mon-Fri 16:00 on trading days: preliminary forecast for the next session
  retrain       Saturday 10:00: walk-forward + promotion gate
  health        every 5 min: stale data / missing forecast alerts
  drift         Mon-Fri 17:00: live accuracy vs evaluation accuracy
Every job records its status in the DB; failures raise an alert (Telegram/webhook).
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import threading
import time

import pandas as pd

from stockai import alerts, logs, registry, store
from stockai.config import MARKET_TZ
from stockai.market_calendar import is_session, market_status

log = logs.get("worker")
HEAVY = threading.Lock()          # forecasts / training / ticker onboarding: one at a time
SYMBOL_RE = re.compile(r"^[A-Z0-9&\-]{1,20}\.(NS|BO)$")
_last_quote_poll = 0.0


def job(name: str, heavy: bool = False, alert: bool = True):
    """Decorator: record status in the DB, serialise heavy work, alert on failure."""
    def wrap(fn):
        def run(*args, **kwargs):
            if heavy and not HEAVY.acquire(blocking=False):
                log.info("%s skipped: another heavy job is running", name)
                return None
            store.job_started(name)
            try:
                result = fn(*args, **kwargs)
                store.job_finished(name, True, None if result is None else str(result)[:500])
                return result
            except Exception as exc:
                log.exception("job %s failed", name)
                logs.capture(exc)
                store.job_finished(name, False, repr(exc)[:500])
                if alert:
                    alerts.send(f"job:{name}", f"Job '{name}' failed: {exc!r}", "error", cooldown=1800)
                return None
            finally:
                if heavy:
                    HEAVY.release()
        run.__name__ = f"job_{name}"
        return run
    return wrap


def _today() -> pd.Timestamp:
    return pd.Timestamp.now(tz=MARKET_TZ).tz_localize(None).normalize()


# ───────────── jobs ─────────────
def poll_quotes() -> str | None:
    """Fetch live quotes for the watchlist (frequent, light, not recorded per run)."""
    global _last_quote_poll
    state = market_status()["state"]
    interval = 15 if state in ("open", "pre-open") else 60
    if time.time() - _last_quote_poll < interval - 1:
        return None
    _last_quote_poll = time.time()
    from stockai.data.fetch_prices import get_quote_provider
    from stockai.tickers import active_tickers

    provider = get_quote_provider()
    ok, failed = 0, []
    for t in active_tickers():
        try:
            store.put_quote(t, provider(t))
            ok += 1
        except Exception as exc:
            failed.append(t)
            log.warning("quote %s failed: %s", t, exc)
    store.kv_set("quotes_polled_at", str(time.time()))
    if failed and not ok:
        raise RuntimeError(f"all quote requests failed ({', '.join(failed)})")
    return f"{ok} ok, {len(failed)} failed"


@job("news")
def news_job():
    from stockai.pipeline import refresh_all_news
    return refresh_all_news()


@job("final", heavy=True)
def final_job():
    if not is_session(_today()):
        return "not a trading day"
    from stockai.pipeline import run_all
    return run_all()


@job("preliminary", heavy=True)
def preliminary_job():
    if not is_session(_today()):
        return "not a trading day"
    from stockai.pipeline import run_all
    return run_all()


def _run_retrain_subprocess() -> str:
    """Run model retraining in an isolated subprocess so TensorFlow memory is reclaimed."""
    proc = subprocess.run(
        [sys.executable, "-m", "stockai.pipeline", "--retrain"],
        capture_output=True, text=True, timeout=7200,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "retrain failed").strip()[-400:]
        raise RuntimeError(f"retrain subprocess exited {proc.returncode}: {err}")
    return (proc.stdout or "retrained").strip()[-500:]


@job("retrain", heavy=True)
def retrain_job():
    return _run_retrain_subprocess()


def _run_continuous_subprocess() -> str:
    """Run incremental continuous learning in an isolated subprocess."""
    proc = subprocess.run(
        [sys.executable, "-m", "stockai.pipeline", "--continuous"],
        capture_output=True, text=True, timeout=3600,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "continuous learn failed").strip()[-400:]
        raise RuntimeError(f"continuous learn subprocess exited {proc.returncode}: {err}")
    return (proc.stdout or "updated").strip()[-500:]


@job("continuous", heavy=True)
def continuous_job():
    return _run_continuous_subprocess()


@job("health", alert=False)
def health_job():
    """Alert on stale prices during market hours or a missing morning forecast."""
    from stockai.tickers import active_tickers

    st = market_status()
    problems = []
    if st["state"] == "open":
        for t in active_tickers():
            q = store.get_quote(t)
            age = time.time() - q[1] if q else None
            if age is None or age > 600:
                problems.append(f"{t}: no live price for {int(age or 0) // 60} min")
                alerts.send(f"stale-quote:{t}", f"{t}: live price not updated for "
                            f"{int(age or 0) // 60} min during market hours", cooldown=3600)
    now = pd.Timestamp.now(tz=MARKET_TZ).tz_localize(None)
    today = now.normalize()
    if is_session(today) and now.hour * 60 + now.minute >= 9 * 60 + 5 and st["state"] != "closed":
        for t in active_tickers():
            out = store.get_output(t)
            if not out or out["prediction"]["for_date"] != today.strftime("%Y-%m-%d"):
                problems.append(f"{t}: no forecast for today")
                alerts.send(f"missing-forecast:{t}:{today.date()}",
                            f"{t}: no forecast for today's session", "error", cooldown=6 * 3600)
    return "; ".join(problems) or "ok"


@job("drift", alert=False)
def drift_job():
    """Compare live direction accuracy with the walk-forward estimate."""
    from stockai.pipeline import overall_track_record

    v = registry.current_version()
    if not v:
        return "no live model"
    meta = registry.load_meta(v)
    expected = meta["pooled_metrics"][meta["live_key"]]["directional_accuracy"]
    live = overall_track_record(60)
    store.kv_set("live_accuracy", f"{live['accuracy']}|{live['n']}")
    if live["n"] >= 40 and live["accuracy"] is not None and live["accuracy"] < expected - 8:
        alerts.send("drift", f"Live direction accuracy {live['accuracy']}% over {live['n']} forecasts "
                    f"is well below the evaluated {expected:.1f}% - consider retraining", cooldown=86400)
    return f"live {live['accuracy']}% (n={live['n']}) vs evaluated {expected:.1f}%"


# ───────────── commands from the API ─────────────
def _add_ticker(symbol: str, name: str | None, query: str | None) -> str:
    from stockai.data.fetch_news import bootstrap
    from stockai.data.fetch_prices import fetch_daily
    from stockai.features.sentiment import scored_news
    from stockai.pipeline import run_ticker

    symbol = symbol.upper().strip()
    if not SYMBOL_RE.match(symbol):
        raise ValueError(f"'{symbol}' is not an NSE/BSE symbol like TCS.NS")
    fetch_daily(symbol, use_cache=False)          # validates that the symbol has data
    if not name:
        try:
            import yfinance as yf
            info = yf.Ticker(symbol).get_info()
            name = info.get("longName") or info.get("shortName")
        except Exception:
            name = None
    name = name or symbol.split(".")[0]
    store.add_ticker(symbol, name, query or f"{name} share")
    added = bootstrap(symbol, 24)
    scored_news(symbol)
    run_ticker(symbol, collect_news=False)
    return f"added {symbol} ({name}), {added} headlines"


def handle_commands() -> None:
    cmd = store.claim_next()
    if not cmd:
        return
    kind, payload = cmd["kind"], cmd["payload"]
    log.info("command %s %s", kind, payload)
    if kind == "remove_ticker":
        try:
            store.disable_ticker(payload["symbol"])
            store.delete_output(payload["symbol"])
            store.finish_command(cmd["id"], True, f"removed {payload['symbol']}")
        except Exception as exc:
            log.exception("command %s failed", kind)
            store.finish_command(cmd["id"], False, repr(exc))
        return
    if not HEAVY.acquire(timeout=1800):
        store.finish_command(cmd["id"], False, "worker busy")
        return
    try:
        if kind == "refresh":
            from stockai.pipeline import run_ticker
            run_ticker(payload["ticker"])
            result = "forecast updated"
        elif kind == "add_ticker":
            result = _add_ticker(payload["symbol"], payload.get("name"), payload.get("query"))
        elif kind == "retrain":
            result = _run_retrain_subprocess()
        elif kind == "continuous_learn":
            result = _run_continuous_subprocess()
        elif kind == "sync_news":
            from stockai.pipeline import refresh_all_news
            result = str(refresh_all_news())
        else:
            raise ValueError(f"unknown command {kind}")
        store.finish_command(cmd["id"], True, result)
    except Exception as exc:
        log.exception("command %s failed", kind)
        logs.capture(exc)
        store.finish_command(cmd["id"], False, repr(exc))
    finally:
        HEAVY.release()


# ───────────── start-up ─────────────
def first_run() -> None:
    """Bring an empty installation to a working state."""
    from stockai.pipeline import models_ready, run_all
    from stockai.tickers import active_tickers, news_keys

    if store.news_count() == 0:
        from stockai.data.fetch_news import bootstrap
        for k in news_keys():
            log.info("first run: backfilling news for %s", k)
            bootstrap(k, 24)
    if not models_ready() or any(store.get_output(t) is None for t in active_tickers()):
        with HEAVY:
            run_all()


def main() -> None:
    from apscheduler.executors.pool import ThreadPoolExecutor
    from apscheduler.schedulers.blocking import BlockingScheduler

    logs.setup("worker")
    store.configure()
    log.info("worker starting (live model: %s)", registry.current_version())
    threading.Thread(target=job("startup", heavy=False)(first_run), daemon=True).start()

    sched = BlockingScheduler(timezone=MARKET_TZ, executors={"default": ThreadPoolExecutor(6)},
                              job_defaults={"coalesce": True, "max_instances": 1,
                                            "misfire_grace_time": 300})
    sched.add_job(job("quotes", alert=False)(poll_quotes), "interval", seconds=5, id="quotes")
    sched.add_job(handle_commands, "interval", seconds=3, id="commands")
    sched.add_job(news_job, "interval", minutes=15, id="news")
    sched.add_job(final_job, "cron", day_of_week="mon-fri", hour=8, minute=40, id="final")
    sched.add_job(preliminary_job, "cron", day_of_week="mon-fri", hour=16, minute=0, id="preliminary")
    sched.add_job(continuous_job, "cron", day_of_week="mon-fri", hour=15, minute=45, id="continuous")
    learn_hours = int(os.getenv("CONTINUOUS_LEARN_HOURS", "4"))
    if learn_hours > 0:
        sched.add_job(continuous_job, "interval", hours=learn_hours, id="continuous_periodic")
    sched.add_job(retrain_job, "cron", day_of_week="sat", hour=10, minute=0, id="retrain")
    sched.add_job(health_job, "interval", minutes=5, id="health")
    sched.add_job(drift_job, "cron", day_of_week="mon-fri", hour=17, minute=0, id="drift")

    def _stop(*_):
        log.info("worker stopping")
        sched.shutdown(wait=False)
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    def _publish_schedule():
        import json
        store.kv_set("schedule", json.dumps({j.id: j.next_run_time.isoformat() if j.next_run_time else None
                                             for j in sched.get_jobs()}))
        store.kv_set("worker_heartbeat", str(time.time()))
    sched.add_job(_publish_schedule, "interval", seconds=20, id="heartbeat", next_run_time=pd.Timestamp.now(tz=MARKET_TZ).to_pydatetime())
    sched.start()


if __name__ == "__main__":
    main()
