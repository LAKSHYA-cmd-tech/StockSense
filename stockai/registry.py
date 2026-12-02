"""Model registry and promotion gate.

Every training run is saved as a version in models/registry/<version>/ (LSTM
ensemble, scaler, calibrator, metrics). models/current.json points at the version
the live system uses. A new version is promoted only if it passes the gate;
otherwise the current one stays live. Every decision is logged.

    python -m stockai.registry list
    python -m stockai.registry promote <version>     # manual promote / rollback
"""
from __future__ import annotations

import json
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from stockai import logs
from stockai.config import MODEL_DIR

log = logs.get(__name__)
REG_DIR = MODEL_DIR / "registry"
CURRENT = MODEL_DIR / "current.json"
HISTORY = MODEL_DIR / "promotions.json"
KEEP_VERSIONS = 8

# Gate tolerances (walk-forward, all stocks pooled, calibrated live model)
TOL_ACCURACY = 1.0      # percentage points of direction accuracy we accept losing
TOL_BRIER = 0.005       # Brier score (lower is better) we accept losing


def new_version() -> str:
    return "v" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def version_dir(v: str) -> Path:
    return REG_DIR / v


def _kv_get_json(key: str, default=None):
    try:
        from stockai import store
        raw = store.kv_get(key)
        return json.loads(raw) if raw else default
    except Exception:
        return default


def _sync_kv() -> None:
    """Mirror registry metadata to DB so a diskless API container sees live model state."""
    try:
        from stockai import store
        cur = current_version()
        if cur:
            store.kv_set("registry_current", json.dumps(cur))
        store.kv_set("registry_versions", json.dumps(_local_versions()))
        if HISTORY.exists():
            store.kv_set("registry_promotions", HISTORY.read_text())
    except Exception as exc:
        log.debug("registry kv sync skipped: %s", exc)


def current_version() -> str | None:
    if CURRENT.exists():
        v = json.loads(CURRENT.read_text()).get("version")
        if v and version_dir(v).exists():
            return v
    return _kv_get_json("registry_current")


def current_dir() -> Path | None:
    v = current_version()
    return version_dir(v) if v and version_dir(v).exists() else None


def load_meta(v: str) -> dict:
    return json.loads((version_dir(v) / "meta.json").read_text())


def _log_decision(entry: dict) -> None:
    hist = json.loads(HISTORY.read_text()) if HISTORY.exists() else []
    hist.append(entry)
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_text(json.dumps(hist[-100:], indent=2))
    _sync_kv()


def history() -> list[dict]:
    if HISTORY.exists():
        return json.loads(HISTORY.read_text())
    return _kv_get_json("registry_promotions", [])


def set_current(v: str, reason: str) -> None:
    CURRENT.parent.mkdir(parents=True, exist_ok=True)
    tmp = CURRENT.with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": v, "since": time.time(), "reason": reason}))
    tmp.replace(CURRENT)
    _sync_kv()
    log.info("live model -> %s (%s)", v, reason)


def _live_metrics(meta: dict) -> dict:
    pm = meta.get("pooled_metrics", {})
    return pm.get(meta.get("live_key", "lstm_full_cal")) or pm.get("lstm_full", {})


def gate(candidate: dict, current: dict | None) -> tuple[bool, str]:
    """Decide whether `candidate` may replace `current` (both are version metas)."""
    cm = _live_metrics(candidate)
    if not cm or not cm.get("n"):
        return False, "candidate has no evaluation results"
    if candidate.get("prediction_std", 1.0) < 1e-4:
        return False, "candidate predictions are constant"
    if current is None:
        return True, "first model"
    om = _live_metrics(current)
    if not om:
        return True, "current model has no comparable metrics"
    acc_c, acc_o = cm["directional_accuracy"], om["directional_accuracy"]
    br_c, br_o = cm.get("brier", 0.25), om.get("brier", 0.25)
    if acc_c < acc_o - TOL_ACCURACY:
        return False, f"direction accuracy {acc_c:.1f}% < current {acc_o:.1f}% - {TOL_ACCURACY}"
    if br_c > br_o + TOL_BRIER:
        return False, f"Brier {br_c:.4f} > current {br_o:.4f} + {TOL_BRIER}"
    return True, f"accuracy {acc_c:.1f}% (current {acc_o:.1f}%), Brier {br_c:.4f} (current {br_o:.4f})"


def consider(v: str) -> tuple[bool, str]:
    """Run the gate for a freshly trained version and promote it if it passes."""
    cand = load_meta(v)
    cur_v = current_version()
    ok, reason = gate(cand, load_meta(cur_v) if cur_v else None)
    _log_decision({"at": time.time(), "candidate": v, "previous": cur_v,
                   "promoted": ok, "reason": reason})
    if ok:
        set_current(v, reason)
    else:
        log.warning("candidate %s NOT promoted: %s (keeping %s)", v, reason, cur_v)
    _prune()
    return ok, reason


def _prune() -> None:
    keep = {current_version()}
    versions = sorted(p.name for p in REG_DIR.glob("v*") if p.is_dir())
    keep.update(versions[-KEEP_VERSIONS:])
    for name in versions:
        if name not in keep:
            shutil.rmtree(REG_DIR / name, ignore_errors=True)


def _local_versions() -> list[dict]:
    cur = json.loads(CURRENT.read_text()).get("version") if CURRENT.exists() else None
    out = []
    for p in sorted(REG_DIR.glob("v*")):
        try:
            m = load_meta(p.name)
        except Exception as exc:  # half-written or corrupt version folder
            log.warning("skipping registry entry %s: %s", p.name, exc)
            continue
        lm = _live_metrics(m)
        out.append({"version": p.name, "trained_at": m.get("trained_at"), "live": p.name == cur,
                    "accuracy": lm.get("directional_accuracy"), "brier": lm.get("brier")})
    return out


def list_versions() -> list[dict]:
    local = _local_versions()
    return local if local else _kv_get_json("registry_versions", [])


if __name__ == "__main__":
    import sys

    if len(sys.argv) >= 3 and sys.argv[1] == "promote":
        if not version_dir(sys.argv[2]).exists():
            sys.exit(f"unknown version {sys.argv[2]}")
        set_current(sys.argv[2], "manual")
        _log_decision({"at": time.time(), "candidate": sys.argv[2], "promoted": True, "reason": "manual"})
    for row in list_versions():
        print(("* " if row["live"] else "  ") + json.dumps(row))
