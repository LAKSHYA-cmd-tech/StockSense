import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { IS_STATIC, api, countdown, fmt, store, waitForCommand } from "./api.js";
import { About, ChartView, ModelView, NewsView, Overview, ScreenerView } from "./components/Views.jsx";
import { AdminPanel, ErrorBoundary, SystemView } from "./components/System.jsx";

const TABS = ["Overview", "Screener", "Chart", "News", "Model", "System", "About"];

function parseHash() {
  const raw = window.location.hash.replace(/^#/, "");
  if (!raw) return {};
  const parts = raw.split("/").map((p) => decodeURIComponent(p));
  if (parts.length === 1) {
    return TABS.includes(parts[0]) ? { tab: parts[0] } : { ticker: parts[0] };
  }
  return {
    ticker: parts[0] || undefined,
    tab: TABS.includes(parts[1]) ? parts[1] : undefined,
  };
}

function useTick(ms) {
  const [, set] = useState(0);
  useEffect(() => { const id = setInterval(() => set((x) => x + 1), ms); return () => clearInterval(id); }, [ms]);
}

function MarketBadge({ status }) {
  useTick(1000);
  if (!status) return null;
  const open = status.state === "open";
  const verb = open ? "closes in" : "opens in";
  return (
    <span className={`pill ${open ? "up" : status.state === "pre-open" ? "amber" : "neutral"}`} title="NSE market status (IST)">
      <span className={`live-dot ${open ? "" : "off"}`} /> {status.label} · {verb} {countdown(status.next_change)}
    </span>
  );
}

function IndexStrip({ indices }) {
  if (!indices) return null;
  const items = [["nifty", "NIFTY 50"], ["vix", "INDIA VIX"], ["sp500", "S&P 500"], ["nasdaq", "NASDAQ"]];
  return (
    <div className="index-strip">
      {items.filter(([k]) => indices[k]).map(([k, label]) => (
        <span key={k} className="idx">
          <span className="hint">{label}</span>
          <b>{Number(indices[k].close).toLocaleString("en-IN", { maximumFractionDigits: 2 })}</b>
          <span className={indices[k].change_pct >= 0 ? "up" : "down"}>{fmt.pct(indices[k].change_pct)}</span>
        </span>
      ))}
    </div>
  );
}

/* Browser notifications for new confident forecasts */
function useForecastNotifications(tickers) {
  const [enabled, setEnabled] = useState(store.get("notify") === "1" && typeof Notification !== "undefined" && Notification.permission === "granted");
  const seen = useRef({});
  useEffect(() => {
    tickers.forEach((t) => {
      const p = t.prediction;
      if (!p) return;
      const prev = seen.current[t.ticker];
      seen.current[t.ticker] = p.made_at;
      if (!enabled || !prev || prev === p.made_at || p.confidence === "low") return;
      try {
        new Notification(`${t.ticker.replace(".NS", "")}: ${Math.round(p.prob_up * 100)}% chance up`, {
          body: `${p.status} forecast for ${fmt.date(p.for_date)}: ${fmt.price(p.price)} (${p.confidence} confidence)`,
          tag: `forecast-${t.ticker}`,
        });
      } catch { /* some browsers only allow notifications from a service worker */ }
    });
  }, [tickers, enabled]);
  const toggle = async () => {
    if (enabled) { setEnabled(false); store.set("notify", "0"); return; }
    if (typeof Notification === "undefined") return;
    const perm = await Notification.requestPermission();
    const ok = perm === "granted";
    setEnabled(ok); store.set("notify", ok ? "1" : "0");
  };
  return [enabled, toggle, typeof Notification !== "undefined"];
}

export default function App() {
  const initialHash = useRef(parseHash());
  const [tickers, setTickers] = useState([]);
  const [tickerFilter, setTickerFilter] = useState("");
  const [sortBy, setSortBy] = useState("default");
  const [sel, setSel] = useState(null);
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [quote, setQuote] = useState(null);
  const [mstatus, setMstatus] = useState(null);
  const [streamOk, setStreamOk] = useState(false);
  const [watch, setWatch] = useState({});
  const [lastTick, setLastTick] = useState(null);
  const [tab, setTab] = useState(() => {
    const h = initialHash.current.tab;
    if (h) return h;
    const saved = store.get("tab");
    return TABS.includes(saved) ? saved : "Overview";
  });
  const [refreshing, setRefreshing] = useState(null);
  const [adminOpen, setAdminOpen] = useState(false);
  const [toast, setToast] = useState(null);
  const versions = useRef({});
  const [notify, toggleNotify, canNotify] = useForecastNotifications(tickers);

  const showToast = useCallback((msg, cls = "neutral") => {
    setToast({ msg, cls });
  }, []);

  useEffect(() => {
    if (!toast) return undefined;
    const id = setTimeout(() => setToast(null), 5000);
    return () => clearTimeout(id);
  }, [toast]);

  const loadTickers = useCallback(() => api.tickers().then((list) => { setTickers(list); return list; }), []);

  useEffect(() => {
    loadTickers()
      .then((list) => {
        const hTick = initialHash.current.ticker;
        const saved = store.get("ticker");
        const pick = list.find((t) => t.ticker === hTick)
          || list.find((t) => t.ticker === saved)
          || list.find((t) => t.ready)
          || list[0];
        if (pick) setSel(pick.ticker);
      })
      .catch((e) => setError(`Cannot reach the API (${e.message}).`));
    api.market().then((m) => setMstatus(m.status)).catch(() => {});
  }, [loadTickers]);

  useEffect(() => {
    const onHash = () => {
      const { ticker, tab: nextTab } = parseHash();
      if (nextTab) setTab(nextTab);
      if (ticker && tickers.some((t) => t.ticker === ticker)) setSel(ticker);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [tickers]);

  useEffect(() => {
    if (!sel) return;
    const nextHash = `#${encodeURIComponent(sel)}/${tab}`;
    if (window.location.hash !== nextHash) {
      window.history.replaceState(null, "", nextHash);
    }
  }, [sel, tab]);

  const loadStock = useCallback((t) => api.stock(t).then((d) => {
    versions.current = { forecast: d.updated_at, news: d.news_updated_at };
    setData(d); setError(null);
    return d;
  }), []);

  // Live stream: the server pushes as soon as the worker stores new prices/forecasts.
  useEffect(() => {
    if (!sel) return undefined;
    store.set("ticker", sel);
    setData(null); setQuote(null); setError(null);
    let alive = true;
    loadStock(sel).catch((e) => alive && setError(e.message));
    const es = api.stream(sel);
    if (es.isStatic) setStreamOk(true);
    es.onopen = () => alive && setStreamOk(true);
    es.onerror = () => alive && setStreamOk(false);
    es.onmessage = (ev) => {
      if (!alive) return;
      const msg = JSON.parse(ev.data);
      setLastTick(Date.now());
      setStreamOk(true);
      if (msg.quote) setQuote(msg.quote);
      if (msg.watch) setWatch(msg.watch);
      if (msg.market_status) setMstatus(msg.market_status);
      const v = versions.current;
      if ((msg.forecast_updated_at && msg.forecast_updated_at !== v.forecast)
        || (msg.news_updated_at && msg.news_updated_at !== v.news)) {
        loadStock(sel).catch(() => {});
        loadTickers().catch(() => {});
      }
    };
    return () => { alive = false; es.close(); };
  }, [sel, loadStock, loadTickers]);

  useEffect(() => { store.set("tab", tab); }, [tab]);
  useEffect(() => {   // keep the selection valid when the watchlist changes
    if (tickers.length && sel && !tickers.find((t) => t.ticker === sel)) setSel(tickers[0].ticker);
  }, [tickers, sel]);

  const refresh = async () => {
    if (!sel || refreshing) return;
    if (!store.get("adminKey")) { setAdminOpen(true); return; }
    try {
      setRefreshing("Queued…");
      const r = await api.refresh(sel);
      if (r.command_id) {
        const c = await waitForCommand(r.command_id, (c) => setRefreshing(c.status === "running" ? "Forecasting…" : "Queued…"));
        if (c.status === "error") showToast(`Forecast refresh failed: ${c.result}`, "down");
        else showToast(`Forecast updated for ${sel.replace(/\.(NS|BO)$/, "")}`, "up");
      }
      await loadStock(sel); await loadTickers();
    } catch (e) {
      if (e.status === 401 || e.status === 403) setAdminOpen(true);
      else showToast(e.message, "down");
    } finally { setRefreshing(null); }
  };

  const current = tickers.find((t) => t.ticker === sel);
  const visibleTickers = useMemo(() => {
    const tq = tickerFilter.trim().toLowerCase();
    let list = tq
      ? tickers.filter((t) => t.ticker.toLowerCase().includes(tq) || (t.name || "").toLowerCase().includes(tq))
      : [...tickers];
    if (sortBy === "bullish") {
      list.sort((a, b) => (b.prediction?.prob_up ?? -1) - (a.prediction?.prob_up ?? -1));
    } else if (sortBy === "change") {
      const chgOf = (t) => watch[t.ticker]?.change_pct ?? t.live_change_pct ?? t.change_pct ?? -999;
      list.sort((a, b) => chgOf(b) - chgOf(a));
    } else if (sortBy === "name") {
      list.sort((a, b) => (a.ticker || "").localeCompare(b.ticker || ""));
    }
    return list;
  }, [tickers, tickerFilter, sortBy, watch]);

  return (
    <div className="app">
      <aside className="glass sidebar" aria-label="Stocks">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="white" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round"><path d="M3 17l6-6 4 4 8-8" /></svg>
          </span>
          <div>StockSense<small>AI Market Intelligence</small></div>
        </div>
        <div className="side-label">Watchlist ({tickers.length})</div>
        <div className="side-controls">
          <input
            type="search"
            className="side-search"
            placeholder="Search stocks…"
            value={tickerFilter}
            onChange={(e) => setTickerFilter(e.target.value)}
            aria-label="Search watchlist"
          />
          <select className="sort-select" value={sortBy} onChange={(e) => setSortBy(e.target.value)} aria-label="Sort watchlist">
            <option value="default">Default</option>
            <option value="bullish">Bullish %</option>
            <option value="change">Day %</option>
            <option value="name">A–Z</option>
          </select>
        </div>
        <div className="ticker-list">
          {visibleTickers.map((t) => {
            const p = t.prediction;
            const w = watch[t.ticker];
            const price = w?.price ?? t.live_price ?? t.last_close;
            const chg = w?.change_pct ?? t.live_change_pct ?? t.change_pct;
            const pctUp = p ? Math.round(p.prob_up * 100) : null;
            const bias = p ? (p.prob_up >= 0.55 ? "Bullish" : p.prob_up <= 0.45 ? "Bearish" : "Neutral") : null;
            const biasCls = p ? (p.prob_up >= 0.55 ? "up" : p.prob_up <= 0.45 ? "down" : "neutral") : "hint";
            return (
              <button key={t.ticker} className={`ticker-btn ${t.ticker === sel ? "active" : ""}`} onClick={() => setSel(t.ticker)}>
                <span>
                  <div className="sym">{t.ticker.replace(/\.(NS|BO)$/, "")}</div>
                  <div className="nm">
                    {p ? <span className={biasCls}>{bias} · {pctUp}%</span> : <span className="hint">Preparing…</span>}
                  </div>
                </span>
                <span className="right">
                  <div key={price} className={w ? "flash" : ""}>{price != null ? fmt.price(price) : "—"}</div>
                  <div className={chg == null ? "neutral" : chg >= 0 ? "up" : "down"}>{chg != null ? fmt.pct(chg) : ""}</div>
                </span>
              </button>
            );
          })}
          {!visibleTickers.length && <p className="hint" style={{ padding: "8px 10px" }}>No matching stocks.</p>}
        </div>
        <div className="side-foot">
          <span className={`live-dot ${streamOk ? "" : "off"}`} /> {IS_STATIC ? "Interactive Snapshot Demo" : streamOk ? "Live feed connected" : "Reconnecting…"}<br />
          {IS_STATIC ? "Model v20261202 · FinBERT AI" : mstatus?.state === "open" ? "Quotes refresh every 15s" : "After-hours · checking every 60s"}<br />
          NSE Equities · FinBERT News AI
        </div>
      </aside>

      <main className="main">
        <header className="glass topbar">
          <div>
            <h1>{current ? current.name : "StockSense"}</h1>
            <div className="sub">
              {sel && <span>{sel}</span>}
              <MarketBadge status={mstatus} />
            </div>
          </div>
          <div className="row">
            <nav className="glass tabs" aria-label="Sections">
              {TABS.map((t) => (
                <button key={t} className={`tab ${tab === t ? "active" : ""}`} onClick={() => setTab(t)} aria-current={tab === t ? "page" : undefined}>{t}</button>
              ))}
            </nav>
            <button className="btn" onClick={refresh} disabled={!sel || !!refreshing} title="Run a fresh forecast for this stock (requires workspace token)">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round"><path d="M21 12a9 9 0 1 1-3-6.7L21 8" /><path d="M21 3v5h-5" /></svg>
              {refreshing || "Refresh Forecast"}
            </button>
            {canNotify && (
              <button className={`btn icon ${notify ? "on" : ""}`} onClick={toggleNotify} title={notify ? "Forecast alerts enabled" : "Enable browser alerts for high-conviction forecasts"} aria-pressed={notify} aria-label="Forecast alerts">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="M6 8a6 6 0 1 1 12 0c0 7 3 9 3 9H3s3-2 3-9" /><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" /></svg>
              </button>
            )}
            <button className="btn icon" onClick={() => setAdminOpen(true)} title="Workspace settings & watchlist manager" aria-label="Workspace settings">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" /></svg>
            </button>
          </div>
          <IndexStrip indices={data?.market} />
        </header>

        <ErrorBoundary key={`${tab}-${sel}`}>
          {tab === "About" ? <About /> : tab === "System" ? <SystemView /> : tab === "Screener" ? (
            <ScreenerView tickers={tickers} watch={watch} selected={sel} onSelect={(t) => { setSel(t); setTab("Overview"); }} />
          ) : error && !data ? (
            <section className="glass card empty">
              <p>{error}</p>
              <p className="hint">Preparing historical data and forecasts for this stock. Updates appear automatically.</p>
            </section>
          ) : !data ? (
            <div className="grid cols-3"><div className="glass skeleton" /><div className="glass skeleton" /><div className="glass skeleton" /></div>
          ) : (
            <>
              {tab === "Overview" && <Overview data={data} quote={quote} status={mstatus} lastTick={lastTick} onOpenTab={setTab} />}
              {tab === "Chart" && <ChartView data={data} />}
              {tab === "News" && <NewsView data={data} />}
              {tab === "Model" && <ModelView data={data} />}
            </>
          )}
        </ErrorBoundary>
        <footer className="foot hint">StockSense AI Analytics · Probabilistic forecasts are for informational and educational use only, not financial advice. Market quotes may be delayed.</footer>
      </main>
      <AdminPanel open={adminOpen} onClose={() => setAdminOpen(false)} tickers={tickers} onChanged={() => { loadTickers(); if (sel) loadStock(sel).catch(() => {}); }} />
      {toast && (
        <div className="toast" role="status">
          <span className={toast.cls}>{toast.msg}</span>
          <button className="tf-btn" onClick={() => setToast(null)} aria-label="Dismiss">✕</button>
        </div>
      )}
    </div>
  );
}
