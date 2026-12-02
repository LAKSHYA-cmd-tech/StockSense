# StockSense: Real-Time Stock Market Prediction with LSTM and Sentiment Analysis

B.Tech CSE (AI) project, SSIPMT Raipur · v3.0

A live forecasting system for NSE stocks. Each session it forecasts the closing
price and a **calibrated probability that the stock closes up**, using an LSTM
ensemble, market context and **FinBERT** news sentiment. It streams live prices to a
glassmorphism dashboard, scores its own forecasts as sessions close, and runs as
two services (API + worker) on a database.

> Educational project. Forecasts are estimates, not investment advice.

## Architecture
```
            ┌──────────────── worker (python -m stockai.worker) ────────────────┐
 Yahoo ───► │ quotes 15 s · news 15 min (FinBERT) · forecasts 08:40/16:00 IST    │
 Google ──► │ weekly retrain + promotion gate · health/drift checks · alerts     │
 News       │ executes admin commands (refresh, add/remove stock, retrain)       │
            └───────────────┬────────────────────────────────────────────────────┘
                            │ writes                         models/registry/<version>
                     ┌──────▼──────┐                         (LSTM ensemble, scaler,
                     │  database   │ SQLite (local) /         calibrator, metrics)
                     │ PostgreSQL  │ PostgreSQL (production)
                     └──────▲──────┘
                            │ reads / queues commands
            ┌───────────────┴──── api (uvicorn api.main:app) ───────────────────┐
 browser ◄──│ REST + Server-Sent Events · admin API key · rate limits · CSP     │
 (PWA)      │ /metrics (Prometheus) · /api/health · serves the dashboard         │
            └────────────────────────────────────────────────────────────────────┘
```
The API never loads TensorFlow, FinBERT or Yahoo; it only reads what the worker stores.
You can run several API replicas behind a load balancer; run **one** worker.

## What runs when (IST)
| When | Job |
|---|---|
| every 15 s (market hours), 60 s otherwise | live quotes for the watchlist, pushed to browsers |
| every 15 min | collect headlines, score new ones with FinBERT, refresh sentiment |
| 16:00 Mon–Fri (trading days) | **preliminary** forecast for the next session |
| 08:40 Mon–Fri (trading days) | **final** forecast: includes last night's US session + news to 09:00 |
| every 5 min | health check: stale prices or missing forecast → alert |
| 17:00 Mon–Fri | drift check: live accuracy vs evaluated accuracy → alert if far below |
| Saturday 10:00 | retrain → walk-forward evaluation → **promotion gate** |

## Model
- **Inputs**: price indicators (returns, RSI, MACD, moving-average gaps, volatility, volume);
  market context (Nifty 50, India VIX, overnight S&P 500 and Nasdaq); FinBERT sentiment of stock
  and market headlines (mean, share positive/negative, count, 3-session trend).
- **Timing rule**: the forecast for session D uses only news published before 09:00 IST on D and the
  US session that closed overnight. Unit tests check this.
- **Network**: "wide & deep" LSTM (30-session window + shortcut for the latest day), two heads:
  next-day % return and P(up); ensemble of 3 seeds; one model pooled across all stocks.
- **Calibration**: Platt scaling so a "55% up" forecast means about 55%; fitted on out-of-sample
  predictions, reported with cross-fitting.

## Evaluation
Walk-forward: the last ~15 months are split into 4 blocks, and every model is retrained before each
block on data strictly before it. Compared on the same days: the live model (calibrated), the raw
LSTM, LSTM without news, LSTM price-only, gradient boosting, linear/logistic regression, "follow
last night's S&P 500" and "tomorrow = today". Each gets a binomial p-value against a coin flip,
and the live model gets paired McNemar tests against each alternative. Everything is shown in the
dashboard's **Model** tab, and the training command prints it.

## Model registry and promotion gate
Every training run is saved as `models/registry/<version>/`. A new version goes live only if its
walk-forward direction accuracy is within 1 point of the current model and its Brier score is not
more than 0.005 worse, and its predictions aren't constant. Decisions are logged
(`models/promotions.json`, shown in the **System** tab). Manual control:
```powershell
python -m stockai.registry list
python -m stockai.registry promote v20261201-104500     # roll back / forward
```

## Run locally (Windows)
Requires Python 3.10–3.12 and Node.js 18+. Keep the folder path short (e.g. `C:\projects\stock-sentiment`).
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.lock
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
cd web; npm ci; npm run build; cd ..
.\run.ps1
```
`run.ps1` creates `.env` with a random `ADMIN_TOKEN` on first run, then starts the worker
(background, log in `outputs\worker.log`) and the API on http://127.0.0.1:8000. On an empty
database the worker backfills 24 months of news and trains the first model (20–40 min on CPU).
Paste the `ADMIN_TOKEN` from `.env` into the dashboard's **Admin** panel (gear icon) to enable the
Update button, add or remove stocks, and retrain.

## Run in production (Docker / Render / Railway / GHCR)
```powershell
copy .env.example .env      # set ADMIN_TOKEN, POSTGRES_PASSWORD, optional alerts/Sentry
docker compose up -d --build
```
Services: `db` (PostgreSQL 16), `api` (port 8000, health check), `worker` (heartbeat health
check). Put an HTTPS reverse proxy in front (Caddy/Nginx/your host's). The worker needs about
4–6 GB RAM (TensorFlow + FinBERT).

- **Hugging Face Spaces (Free 16 GB RAM)**: Create a new **Docker** Space on [huggingface.co/new-space](https://huggingface.co/new-space), or add an `HF_TOKEN` secret to your GitHub repo (`Settings → Secrets and variables → Actions`) to auto-sync via [hf-space.yml](.github/workflows/hf-space.yml). The container automatically detects `SPACE_ID`, binds port `7860`, and runs both the API and continuous-learning worker together. Optional: set `DATABASE_URL` (e.g. Neon/Supabase Postgres) and `ADMIN_TOKEN` in Space **Settings → Variables and secrets** so history persists across restarts.
- **GitHub Container Registry (GHCR)**: Pushing to `main` runs CI (`ruff`, `pytest`, `npm run build`) and publishes `ghcr.io/<owner>/<repo>:latest`.
- **Render**: Connect your GitHub repo via [render.yaml](render.yaml) (Blueprint deploy).
- **Railway**: Connect your GitHub repo using [railway.json](railway.json) and add a worker service running `python -m stockai.worker`.

## Monitoring and alerts
- `GET /api/health`: database, worker heartbeat, quote ages, live model (for uptime monitors)
- `GET /metrics`: Prometheus metrics (HTTP traffic, quote age per stock, job success, worker heartbeat, P(up))
- **Alerts**: job failures, stale prices during market hours, missing morning forecast, accuracy
  drift → Telegram (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`) and/or a webhook (`ALERT_WEBHOOK_URL`),
  de-duplicated
- **Errors**: Sentry (`SENTRY_DSN`); structured JSON logs with `LOG_FORMAT=json`
- **System tab** in the dashboard: jobs, next runs, data freshness, model versions, promotion decisions

## Security
- Admin endpoints (refresh, add/remove stock, retrain) need `X-API-Key: <ADMIN_TOKEN>`; without
  the token they are disabled
- Per-IP rate limiting (`RATE_LIMIT`/min; admin and POST endpoints get 1/8)
- Strict security headers and Content-Security-Policy; CORS limited to `CORS_ORIGINS`
- Input validation on symbols; the watchlist is capped (`MAX_TICKERS`)
- Containers run as a non-root user; secrets come only from the environment (`.env` is git-ignored)

## API
| Endpoint | Auth | Returns |
|---|---|---|
| `GET /api/health` | – | service health |
| `GET /api/market` | – | NSE status, indices, job schedule |
| `GET /api/system` | – | jobs, freshness, model versions, promotions, live track record |
| `GET /api/tickers` | – | watchlist with live prices and forecasts |
| `GET /api/stock/{t}` | – | everything for the dashboard |
| `GET /api/stream/{t}` | – | live Server-Sent Events (prices, forecast/news updates) |
| `GET /api/quote/{t}`, `/api/news/{t}` | – | latest quote / scored headlines |
| `POST /api/refresh/{t}` | key | queue a new forecast |
| `POST /api/admin/tickers` | key | queue adding a stock `{"symbol": "ITC.NS"}` |
| `DELETE /api/admin/tickers/{t}` | key | remove a stock |
| `POST /api/admin/retrain` | key | queue retraining |
| `GET /api/commands/{id}` | – | status of a queued command |
| `GET /metrics` | – | Prometheus |

## Development
```powershell
python -m pytest            # 33 tests: timing/leakage rules, features, storage, queue, gate, calibration, API security
ruff check stockai api tests scripts
python -m stockai.models.train --folds 2 --eval-seeds 1    # quick evaluation
python -m stockai.data.fetch_news --export data\news_export # dataset export (CSV)
python scripts\migrate_files_to_db.py                       # import v1/v2 file storage
```
CI (`.github/workflows/ci.yml`) runs lint, tests, the frontend build and the Docker build on every push.

## Not included: needs your accounts or decisions
- **Hosting**: needs your cloud account; everything above is ready to deploy.
- **Licensed live data**: Yahoo Finance is unofficial and a few minutes delayed. Add a broker feed
  (Angel One SmartAPI, Upstox, Zerodha Kite) by registering a provider in
  `stockai/data/fetch_prices.py` (`PROVIDERS`) and setting `QUOTE_PROVIDER`.
- **Paid news archives**: free news history starts in late 2024; the worker keeps collecting.
- **GIFT Nifty pre-market data**: likely the strongest overnight signal, but there is no free feed.
- **Regulation**: publishing stock forecasts to the public in India may fall under SEBI's Research
  Analyst rules. Keep it educational or get advice. Yahoo/Google data is not licensed for commercial use.

## Team
Lakshya Sahu (lead), Rishita Rajput, Sumed Sahu · Guide: Digvijay Singh
