"""One-off: import v1/v2 file storage (data/raw, data/news, outputs) into the database.

    python scripts/migrate_files_to_db.py
Safe to re-run: each symbol/key is replaced as a whole.
"""
import json
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stockai import store  # noqa: E402
from stockai.config import DATA_DIR, OUTPUT_DIR  # noqa: E402

store.configure()
raw, news_dir, log_dir = DATA_DIR / "raw", DATA_DIR / "news", OUTPUT_DIR / "forecast_log"

for f in sorted(raw.glob("*.csv")):
    df = pd.read_csv(f, index_col="Date", parse_dates=True)
    store.replace_prices(f.stem, df)
    store.kv_set(f"prices_at:{f.stem}", str(f.stat().st_mtime))
    print(f"prices  {f.stem:14s} {len(df):5d} rows")

for f in sorted(news_dir.glob("*.csv")):
    df = pd.read_csv(f)
    df["published"] = pd.to_datetime(df["published"], utc=True, format="ISO8601")
    store.replace_news(f.stem, df)
    print(f"news    {f.stem:14s} {len(df):5d} headlines")

for f in sorted(log_dir.glob("*.csv")) if log_dir.exists() else []:
    for r in pd.read_csv(f).to_dict("records"):
        store.upsert_forecast({"ticker": f.stem, "for_date": r["for_date"], "made_at": r["made_at"],
                               "status": r["status"], "pred_ret": r["pred_ret"], "prob_up": r["prob_up"],
                               "prob_raw": r["prob_up"], "pred_price": r["pred_price"],
                               "base_close": r["base_close"], "model_version": "v2-files"})
    print(f"log     {f.stem}")

for f in sorted(OUTPUT_DIR.glob("*.json")):
    store.put_output(f.stem, json.loads(f.read_text()))
    print(f"output  {f.stem}")

print("done", time.strftime("%H:%M:%S"))
