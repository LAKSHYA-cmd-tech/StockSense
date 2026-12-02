import { Component, useEffect, useState } from "react";
import { api, fmt, store, waitForCommand } from "../api.js";

/* ───────────── Error boundary: one broken card never blanks the app ───────────── */
export class ErrorBoundary extends Component {
  constructor(props) { super(props); this.state = { error: null }; }
  static getDerivedStateFromError(error) { return { error }; }
  componentDidCatch(error, info) { console.error("UI error", error, info); }
  render() {
    if (this.state.error) {
      return (
        <section className="glass card empty" role="alert">
          <p>Something went wrong while showing this section.</p>
          <button className="btn" onClick={() => this.setState({ error: null })}>Try again</button>
        </section>
      );
    }
    return this.props.children;
  }
}

const JOB_LABELS = {
  quotes: "Live Quote Stream", news: "News & Sentiment Scoring", final: "Final Pre-Market Outlook (08:40)",
  preliminary: "Early Post-Close Outlook (16:00)", continuous: "Continuous Learning",
  retrain: "Weekly Model Retraining", health: "Feed Health Check",
  drift: "Accuracy Drift Check", startup: "Initial Setup",
};

function StatusDot({ ok }) {
  return <span className={`live-dot ${ok ? "" : "off bad"}`} />;
}

/* ───────────── System tab ───────────── */
let _cachedSys = null;

export function SystemView() {
  const [sys, setSys] = useState(_cachedSys);
  const [err, setErr] = useState(null);
  useEffect(() => {
    let alive = true;
    const load = () => api.system().then((s) => { _cachedSys = s; if (alive) { setSys(s); setErr(null); } }).catch((e) => alive && setErr(e.message));
    load();
    const id = setInterval(load, 10_000);
    return () => { alive = false; clearInterval(id); };
  }, []);
  if (err && !sys) return <section className="glass card empty"><p>{err}</p></section>;
  if (!sys) return <div className="glass skeleton" />;
  const sched = sys.schedule || {};
  const ran = Object.fromEntries(sys.jobs.map((j) => [j.name, j]));
  const jobNames = [...new Set([...Object.keys(JOB_LABELS), ...Object.keys(ran)])]
    .filter((n) => ran[n] || n in sched);
  const jobs = jobNames.map((n) => ran[n] || { name: n, status: "not run yet" });

  return (
    <>
      <div className="grid cols-3">
        <section className="glass card">
          <h3>Forecast &amp; Data Engine</h3>
          <div className="big" style={{ fontSize: 26 }}><StatusDot ok={sys.worker_alive} /> {sys.worker_alive ? "Online" : "Offline"}</div>
          <p className="hint">Last heartbeat {fmt.secs(sys.worker_heartbeat_age_s)} ago · source: {sys.quote_provider}</p>
          {!sys.worker_alive && <p className="hint">Start engine with <code>python -m stockai.worker</code></p>}
        </section>
        <section className="glass card">
          <h3>Overall Live Accuracy</h3>
          <div className="big" style={{ fontSize: 26 }}>{sys.live_track_record.accuracy != null ? `${sys.live_track_record.accuracy}%` : "—"}</div>
          <p className="hint">{sys.live_track_record.n ? `Correct direction across ${sys.live_track_record.n} settled sessions` : "Scores populate as sessions settle"}</p>
        </section>
        <section className="glass card">
          <h3>Active AI Model</h3>
          {(() => {
            const live = sys.models.find((m) => m.live);
            return live ? (
              <>
                <div className="big" style={{ fontSize: 20 }}>{live.version}</div>
                <p className="hint">Backtest win rate: {fmt.num(live.accuracy, 1)}% · Calibration error: {fmt.num(live.brier, 4)}</p>
              </>
            ) : <p className="hint">No active model yet</p>;
          })()}
        </section>
      </div>

      <section className="glass card">
        <h3>Automated Schedule</h3>
        <div style={{ overflowX: "auto" }}>
          <table>
            <thead><tr><th>Pipeline Job</th><th>Status</th><th>Last Run</th><th>Duration</th><th>Next Scheduled</th><th>Details</th></tr></thead>
            <tbody>
              {jobs.map((j) => (
                <tr key={j.name}>
                  <td>{JOB_LABELS[j.name] || j.name}</td>
                  <td className={j.status === "ok" ? "up" : j.status === "error" ? "down" : "neutral"}>{j.status}</td>
                  <td>{fmt.time(j.finished_at)}</td>
                  <td>{j.seconds != null ? `${j.seconds}s` : "—"}</td>
                  <td>{fmt.time(sched[j.name])}</td>
                  <td className="hint cell-msg" title={j.message || ""}>{j.message || ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <div className="grid cols-2">
        <section className="glass card">
          <h3>Market Feed Health</h3>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Stock</th><th>Quote Age</th><th>Active Forecast</th><th>Headlines</th></tr></thead>
              <tbody>
                {sys.tickers.map((t) => (
                  <tr key={t.ticker}>
                    <td>{t.ticker}</td>
                    <td className={t.quote_age_s == null || t.quote_age_s > 600 ? "amber-text" : ""}>{fmt.secs(t.quote_age_s)}</td>
                    <td>{t.forecast_for ? `${fmt.date(t.forecast_for)} · ${t.forecast_status === "final" ? "Final" : "Early"}` : "Pending"}</td>
                    <td>{t.headlines.toLocaleString("en-IN")}</td>
                  </tr>
                ))}
                <tr><td>Market-wide news</td><td>—</td><td>—</td><td>{sys.market_headlines.toLocaleString("en-IN")}</td></tr>
              </tbody>
            </table>
          </div>
        </section>
        <section className="glass card">
          <h3>Model Registry</h3>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Version</th><th>Win Rate</th><th>Cal. Error</th><th></th></tr></thead>
              <tbody>
                {sys.models.slice().reverse().map((m) => (
                  <tr key={m.version}>
                    <td>{m.version}</td><td>{fmt.num(m.accuracy, 1)}%</td><td>{fmt.num(m.brier, 4)}</td>
                    <td>{m.live && <span className="pill accent">live</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {sys.promotions.length > 0 && (
            <>
              <h3 style={{ marginTop: 16 }}>Promotion decisions</h3>
              {sys.promotions.map((p) => (
                <p key={p.at} className="hint"><b className={p.promoted ? "up" : "down"}>{p.promoted ? "promoted" : "rejected"}</b> {p.candidate} · {fmt.time(p.at)} · {p.reason}</p>
              ))}
            </>
          )}
        </section>
      </div>
      {sys.pending_commands.length > 0 && (
        <section className="glass card">
          <h3>Queued work</h3>
          {sys.pending_commands.map((c) => <p key={c.id} className="hint">#{c.id} {c.kind} · {c.status} · {fmt.time(c.created_at)}</p>)}
        </section>
      )}
    </>
  );
}

/* ───────────── Admin panel (drawer) ───────────── */
export function AdminPanel({ open, onClose, tickers, onChanged }) {
  const [key, setKey] = useState(store.get("adminKey") || "");
  const [keyState, setKeyState] = useState(null);
  const [symbol, setSymbol] = useState("");
  const [exchange, setExchange] = useState(".NS");
  const [busy, setBusy] = useState(null);
  const [msg, setMsg] = useState(null);

  if (!open) return null;

  const normalizeSym = (raw) => {
    const clean = raw.trim().toUpperCase();
    if (!clean) return "";
    return /\.(NS|BO)$/.test(clean) ? clean : `${clean}${exchange}`;
  };

  const saveKey = async () => {
    store.set("adminKey", key || null);
    try { await api.checkKey(); setKeyState("ok"); } catch (e) { setKeyState(e.message); }
  };
  const run = async (label, fn, onOk) => {
    setBusy(label); setMsg(null);
    try {
      const r = await fn();
      if (r.command_id) {
        setMsg(`${label}: queued, the worker is on it…`);
        const c = await waitForCommand(r.command_id, (c) => setMsg(`${label}: ${c.status}…`));
        setMsg(`${label}: ${c.status}${c.result ? ` — ${c.result}` : ""}`);
        if (c.status === "done" && onOk) onOk();
      } else {
        setMsg(`${label}: ${r.status}`);
        if (onOk) onOk();
      }
      onChanged();
    } catch (e) {
      setMsg(`${label} failed: ${e.message}`);
    } finally { setBusy(null); }
  };

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="glass drawer" onClick={(e) => e.stopPropagation()} aria-label="Workspace Settings">
        <div className="between"><h3>Workspace Settings</h3><button className="btn" onClick={onClose} aria-label="Close">✕</button></div>
        <p className="hint">Management actions require your workspace <code>ADMIN_TOKEN</code> (stored locally in this browser only).</p>
        <label className="field">Access Token
          <input type="password" value={key} onChange={(e) => setKey(e.target.value)} placeholder="Paste ADMIN_TOKEN from .env" />
        </label>
        <div className="row">
          <button className="btn" onClick={saveKey}>Verify &amp; Save</button>
          {keyState && <span className={keyState === "ok" ? "up" : "down"}>{keyState === "ok" ? "Token verified" : keyState}</span>}
        </div>

        <h3 style={{ marginTop: 22 }}>Managed Watchlist</h3>
        {tickers.map((t) => (
          <div key={t.ticker} className="between admin-row">
            <span>{t.ticker} <span className="hint">{t.name}</span></span>
            <button className="btn" disabled={!!busy || tickers.length <= 1} onClick={() => run(`Remove ${t.ticker}`, () => api.removeTicker(t.ticker))}>Remove</button>
          </div>
        ))}
        <form className="row" style={{ marginTop: 10 }} onSubmit={(e) => {
          e.preventDefault();
          const sym = normalizeSym(symbol);
          if (sym) run(`Add ${sym}`, () => api.addTicker(sym), () => setSymbol(""));
        }}>
          <input value={symbol} onChange={(e) => setSymbol(e.target.value)} placeholder="Symbol, e.g. ITC" aria-label="New NSE/BSE symbol" />
          <select value={exchange} onChange={(e) => setExchange(e.target.value)} aria-label="Exchange">
            <option value=".NS">NSE (.NS)</option>
            <option value=".BO">BSE (.BO)</option>
          </select>
          <button className="btn" disabled={!!busy || !symbol.trim()}>Add Stock</button>
        </form>
        <p className="hint">Adding a stock downloads historical prices and 24 months of news before generating its first forecast.</p>

        <h3 style={{ marginTop: 22 }}>Operations &amp; Model</h3>
        <div className="row">
          <button className="btn" disabled={!!busy} onClick={() => run("Sync News", api.syncNews)}>Sync News Now</button>
          <button className="btn" disabled={!!busy} onClick={() => run("Continuous Learn", api.learnNow)}>Learn Now</button>
          <button className="btn" disabled={!!busy} onClick={() => run("Retrain", api.retrain)}>Full Retrain</button>
        </div>
        <p className="hint">Walk-forward evaluation + promotion gate (10–30 min on CPU). The new model only goes live if it is not worse.</p>
        {msg && <p className="admin-msg">{busy && <span className="spinner" />} {msg}</p>}
      </aside>
    </div>
  );
}
