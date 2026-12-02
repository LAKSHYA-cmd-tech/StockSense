import { useEffect, useMemo, useState } from "react";
import { fmt } from "../api.js";
import { AreaChart, CandleChart, CompareChart, Gauge, SentimentBars, SERIES, intradayPoints } from "./Charts.jsx";

const dirClass = (v) => (v == null ? "neutral" : v >= 0 ? "up" : "down");
const arrow = (v) => (v == null ? "" : v >= 0 ? "▲" : "▼");
const time = (iso) => (iso ? new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—");

function InfoTip({ text }) {
  return <span className="info-tip" title={text} aria-label={text}>?</span>;
}

function signalBias(probUp) {
  if (probUp >= 0.55) return { label: "Bullish", cls: "up", verb: "upward" };
  if (probUp <= 0.45) return { label: "Bearish", cls: "down", verb: "downward" };
  return { label: "Balanced", cls: "neutral", verb: "sideways" };
}

function convictionLabel(conf) {
  if (conf === "high") return "High Conviction";
  if (conf === "medium") return "Moderate Conviction";
  return "Low Conviction";
}

function statusMeta(status) {
  if (status === "final") {
    return {
      label: "Final Outlook",
      cls: "accent",
      tip: "Includes overnight US market close and morning headlines up to 09:00 IST.",
    };
  }
  return {
    label: "Early Outlook",
    cls: "amber",
    tip: "Generated after NSE close; refreshes into a Final Outlook at ~08:40 IST before market open.",
  };
}

function ProbBar({ p }) {
  const pct = Math.round(p * 100);
  return (
    <div className="prob">
      <div className="between hint"><span>Bearish</span><span>50%</span><span>Bullish</span></div>
      <div className="bar-track prob-track">
        <div className="bar-fill" style={{ width: `${pct}%`, background: p >= 0.5 ? "linear-gradient(90deg,#16a34a,#22c55e)" : "linear-gradient(90deg,#f43f5e,#fb7185)" }} />
        <span className="mark" style={{ left: "50%" }} />
      </div>
    </div>
  );
}

function RangeBar({ low, high, current }) {
  if (low == null || high == null || current == null || high <= low) return null;
  const pos = Math.max(0, Math.min(100, ((current - low) / (high - low)) * 100));
  return (
    <div className="range-wrap">
      <div className="range-labels">
        <span>Day Low {fmt.price(low)}</span>
        <span>Day High {fmt.price(high)}</span>
      </div>
      <div className="range-track" title={`Current price at ${Math.round(pos)}% of today's range`}>
        <span className="range-dot" style={{ left: `${pos}%` }} />
      </div>
    </div>
  );
}

function SentimentBreakdown({ news }) {
  const counts = useMemo(() => news.reduce((a, n) => {
    a[n.label] = (a[n.label] || 0) + 1;
    return a;
  }, { positive: 0, neutral: 0, negative: 0 }), [news]);
  const total = counts.positive + counts.neutral + counts.negative;
  if (!total) return null;
  const pct = (n) => `${((n / total) * 100).toFixed(1)}%`;
  return (
    <div className="sent-bar-wrap">
      <div className="sent-bar" role="img" aria-label={`${counts.positive} positive, ${counts.neutral} neutral, ${counts.negative} negative headlines`}>
        {counts.positive > 0 && <div className="sent-seg pos" style={{ width: pct(counts.positive) }} />}
        {counts.neutral > 0 && <div className="sent-seg neu" style={{ width: pct(counts.neutral) }} />}
        {counts.negative > 0 && <div className="sent-seg neg" style={{ width: pct(counts.negative) }} />}
      </div>
      <div className="sent-legend">
        <span className="up">{counts.positive} Positive</span>
        <span className="neutral">{counts.neutral} Neutral</span>
        <span className="down">{counts.negative} Negative</span>
      </div>
    </div>
  );
}

function LiveStamp({ lastTick, open }) {
  const [, set] = useState(0);
  useEffect(() => { const id = setInterval(() => set((x) => x + 1), 1000); return () => clearInterval(id); }, []);
  if (!lastTick) return <span className="hint">Connecting…</span>;
  const s = Math.max(0, Math.round((Date.now() - lastTick) / 1000));
  return (
    <span className="hint row" title="Time since last quote check">
      <span className={`live-dot ${open ? "" : "off"}`} />
      {open ? "Live" : "Closed"} · {s}s ago
    </span>
  );
}

function VerdictBanner({ data, onOpenTab }) {
  const p = data.prediction;
  const s = data.sentiment;
  const bias = signalBias(p.prob_up);
  const pct = Math.round(p.prob_up * 100);
  const lastBar = data.history[data.history.length - 1];
  const aboveSma = lastBar && lastBar.sma20 ? lastBar.close >= lastBar.sma20 : null;
  const trendLabel = aboveSma == null ? "Neutral" : aboveSma ? "Above 20D Avg" : "Below 20D Avg";
  const trendCls = aboveSma == null ? "neutral" : aboveSma ? "up" : "down";

  const niftyChg = data.market?.nifty?.change_pct;
  const spChg = data.market?.sp500?.change_pct;
  const mktScore = (niftyChg ?? 0) + (spChg ?? 0);
  const mktLabel = mktScore > 0.3 ? "Tailwind" : mktScore < -0.3 ? "Headwind" : "Mixed";
  const mktCls = mktScore > 0.3 ? "up" : mktScore < -0.3 ? "down" : "neutral";

  const sentLbl = s.latest_count ? s.latest_label : s.week_label;
  const sentCls = sentLbl === "positive" ? "up" : sentLbl === "negative" ? "down" : "neutral";
  const sentWord = sentLbl === "positive" ? "supportive" : sentLbl === "negative" ? "cautious" : "neutral";

  return (
    <section className={`glass card verdict ${bias.cls}`}>
      <div className="between" style={{ flexWrap: "wrap", gap: 8 }}>
        <h3>AI Verdict · {fmt.date(p.for_date)}</h3>
        <span className={`pill ${bias.cls}`}>{bias.label} · {pct}% Probability</span>
      </div>
      <p className="verdict-headline">
        <b>{data.name}</b> shows a <b>{pct}% {bias.label.toLowerCase()}</b> outlook for the next session
        (projected close <b>{fmt.price(p.price)}</b>, {fmt.pct(p.return_pct)}), backed by{" "}
        {sentWord} news sentiment and {mktLabel.toLowerCase()} global market cues.
      </p>
      <div className="drivers">
        <button type="button" className="driver-chip" onClick={() => onOpenTab && onOpenTab("Chart")} title="Open price chart">
          <span className="lbl">Price Trend →</span>
          <b className={trendCls}>{trendLabel}{lastBar?.rsi != null ? ` · RSI ${Math.round(lastBar.rsi)}` : ""}</b>
        </button>
        <div className="driver-chip">
          <span className="lbl">Market Backdrop</span>
          <b className={mktCls}>{mktLabel}</b>
        </div>
        <button type="button" className="driver-chip" onClick={() => onOpenTab && onOpenTab("News")} title="Open news intelligence">
          <span className="lbl">News Sentiment →</span>
          <b className={sentCls}>{sentLbl.replace("-", " ")} ({s.latest_count || s.week_count} articles)</b>
        </button>
      </div>
    </section>
  );
}

const TIMEFRAMES = [
  { key: "1M", days: 21 },
  { key: "3M", days: 63 },
  { key: "6M", days: 126 },
  { key: "1Y", days: 252 },
  { key: "All", days: Infinity },
];

function InteractiveCandles({ history, defaultTf = "6M", allowAll = false, title, onExpand }) {
  const options = allowAll ? TIMEFRAMES : TIMEFRAMES.filter((t) => t.key !== "All");
  const [tf, setTf] = useState(defaultTf);
  const [showSma, setShowSma] = useState(true);
  const [showVol, setShowVol] = useState(true);
  const sliced = useMemo(() => {
    const found = TIMEFRAMES.find((t) => t.key === tf) || TIMEFRAMES[2];
    return found.days === Infinity ? history : history.slice(-found.days);
  }, [history, tf]);

  return (
    <section className="glass solid card">
      <div className="chart-toolbar">
        <div>
          <h3>{title || `Price History · ${tf}`}</h3>
          <span className="hint">Daily candlesticks{showSma ? " · 20-day moving average" : ""}{showVol ? " · volume" : ""}</span>
        </div>
        <div className="row" style={{ gap: 8 }}>
          <div className="tf-pills" role="group" aria-label="Chart timeframe">
            {options.map((t) => (
              <button key={t.key} className={`tf-btn ${tf === t.key ? "active" : ""}`} onClick={() => setTf(t.key)}>{t.key}</button>
            ))}
          </div>
          <div className="tf-pills" role="group" aria-label="Chart overlays">
            <button className={`tf-btn ${showSma ? "active" : ""}`} onClick={() => setShowSma((v) => !v)}>20D Avg</button>
            <button className={`tf-btn ${showVol ? "active" : ""}`} onClick={() => setShowVol((v) => !v)}>Volume</button>
          </div>
          {onExpand && <button className="tf-btn" onClick={onExpand}>Full Chart →</button>}
        </div>
      </div>
      <CandleChart history={sliced} showSma={showSma} showVol={showVol} />
    </section>
  );
}

/* ───────────── Overview ───────────── */
export function Overview({ data, quote, status, lastTick, onOpenTab }) {
  const p = data.prediction;
  const s = data.sentiment;
  const m = data.model.metrics[data.model.live_model] || {};
  const price = quote?.price ?? data.last_close;
  const chg = quote?.change_pct ?? data.change_pct;
  const live = quote?.live && quote.intraday?.length > 1;
  const todayIst = status?.now?.slice(0, 10);
  const tracking = status?.state === "open" && p.for_date === todayIst && quote?.live;
  const bias = signalBias(p.prob_up);
  const st = statusMeta(p.status);

  const points = useMemo(() => (live
    ? intradayPoints(quote.intraday)
    : data.history.slice(-90).map((d) => ({ time: d.date, value: d.close }))), [live, quote, data]);
  const gaugeVal = s.latest_count ? s.latest : s.week;

  return (
    <>
      <VerdictBanner data={data} onOpenTab={onOpenTab} />

      <div className="grid cols-3">
        <section className="glass card">
          <div className="between">
            <h3>Market Price</h3>
            <LiveStamp lastTick={lastTick} open={status?.state === "open"} />
          </div>
          <div key={price} className="big flash">{fmt.price(price)}</div>
          <div className="row">
            <span className={`pill ${dirClass(chg)}`}>{arrow(chg)} {fmt.pct(chg)}</span>
            <span className="hint">{live ? "Intraday session" : `Last close ${fmt.date(data.last_date)}`}</span>
          </div>
          <RangeBar low={quote?.day_low} high={quote?.day_high} current={price} />
          <div style={{ marginTop: 14 }}>
            <AreaChart points={points} positive={(chg ?? 0) >= 0} />
          </div>
          <div className="hint">{live ? "Today, 1-min intervals · delayed feed" : "90-session closing trend"}</div>
        </section>

        <section className="glass card">
          <div className="between">
            <h3>Target · {fmt.date(p.for_date)}</h3>
            <span className={`pill ${st.cls}`} title={st.tip}>{st.label}</span>
          </div>
          <div className={`big ${dirClass(p.return_pct)}`}>{fmt.price(p.price)}</div>
          <div className="row">
            <span className={`pill ${bias.cls}`}>{arrow(p.prob_up - 0.5)} {bias.label} ({Math.round(p.prob_up * 100)}%)</span>
            <span className="hint">{fmt.pct(p.return_pct)} est. · {convictionLabel(p.confidence)}</span>
          </div>
          <ProbBar p={p.prob_up} />
          {(p.return_pct >= 0) !== (p.prob_up >= 0.5) && (
            <p className="hint" style={{ marginTop: 8 }}>Mixed signal: target price and directional odds diverge slightly, suggesting low edge.</p>
          )}
          <dl className="kv">
            <dt>Previous Close ({fmt.date(data.last_date)})</dt><dd>{fmt.price(data.last_close)}</dd>
            <dt>Generated</dt><dd>{time(p.made_at)}</dd>
            <dt>Includes US Close</dt><dd>{fmt.date(p.us_session)}</dd>
            <dt>Historical Win Rate <InfoTip text="Percentage of out-of-sample test sessions where the AI called the closing direction correctly." /></dt><dd>{fmt.num(m.directional_accuracy, 1)}%</dd>
            <dt>Recent Live Accuracy</dt><dd>{data.track_record?.n ? `${data.track_record.accuracy}% (${data.track_record.hits}/${data.track_record.n})` : "Collecting…"}</dd>
          </dl>
        </section>

        <section className="glass card">
          <div className="between">
            <h3>News Sentiment</h3>
            <span className={`pill ${(s.latest_count ? s.latest_label : s.week_label).replace(" ", "-")}`}>{s.latest_count ? s.latest_label : s.week_label}</span>
          </div>
          <Gauge value={gaugeVal} />
          <SentimentBreakdown news={data.news} />
          <dl className="kv">
            <dt>Since Last Close</dt><dd className={dirClass(s.latest_count ? s.latest : null)}>{s.latest_count ? `${fmt.num(s.latest)} (${s.latest_count} articles)` : "No recent articles"}</dd>
            <dt>5-Session Trend</dt><dd className={dirClass(s.week_count ? s.week : null)}>{s.week_count ? `${fmt.num(s.week)} (${s.week_count} articles)` : "—"}</dd>
            <dt>NLP Reader</dt><dd>{s.engine === "finbert" ? "FinBERT Financial AI" : "VADER"}</dd>
          </dl>
        </section>
      </div>

      {tracking && <LiveTracker p={p} quote={quote} lastClose={data.last_close} />}

      <div className="grid span-main">
        <InteractiveCandles history={data.history} defaultTf="6M" title="Price & Trend" onExpand={onOpenTab ? () => onOpenTab("Chart") : null} />
        <section className="glass card">
          <div className="between">
            <h3>Top Headlines</h3>
            {onOpenTab && <button className="tf-btn" onClick={() => onOpenTab("News")}>All {data.news.length} →</button>}
          </div>
          <div className="news-list" style={{ marginTop: 12 }}>
            {data.news.slice(0, 5).map((n) => <NewsItem key={n.link + n.title} n={n} />)}
            {!data.news.length && <p className="hint">No headlines collected yet.</p>}
          </div>
        </section>
      </div>

      <PositionEstimator price={price} prediction={p} metrics={m} />
    </>
  );
}

function PositionEstimator({ price, prediction, metrics }) {
  const [amount, setAmount] = useState(10000);
  const cleanAmt = Math.max(0, Number(amount) || 0);
  const shares = price > 0 ? cleanAmt / price : 0;
  const estReturn = prediction?.return_pct ?? 0;
  const projVal = cleanAmt * (1 + estReturn / 100);
  const projPnl = projVal - cleanAmt;
  const typicalErrPct = metrics?.mape ?? 1.2;
  const riskBand = cleanAmt * (typicalErrPct / 100);

  return (
    <section className="glass card">
      <div className="between" style={{ flexWrap: "wrap", gap: 12 }}>
        <div>
          <h3>Position &amp; Risk Estimator <InfoTip text="Simulates a hypothetical position at the current price using the AI forecast and historical average daily prediction error." /></h3>
          <span className="hint">Hypothetical simulation only — not investment advice</span>
        </div>
        <div className="row" style={{ gap: 6 }}>
          <input
            type="number"
            min="0"
            step="1000"
            className="calc-input"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            aria-label="Simulated investment amount in rupees"
          />
          {[5000, 10000, 50000, 100000].map((v) => (
            <button key={v} type="button" className={`tf-btn ${cleanAmt === v ? "active" : ""}`} onClick={() => setAmount(v)}>
              ₹{v >= 100000 ? "1L" : `${v / 1000}k`}
            </button>
          ))}
        </div>
      </div>
      <div className="calc-grid">
        <div className="calc-stat">
          <span className="hint">Estimated Shares</span>
          <b>{shares.toFixed(2)}</b>
          <span className="hint">at {fmt.price(price)}/share</span>
        </div>
        <div className="calc-stat">
          <span className="hint">Projected Next-Session Value</span>
          <b className={dirClass(projPnl)}>{fmt.price(projVal)}</b>
          <span className={dirClass(projPnl)}>{projPnl >= 0 ? "+" : "−"}₹{Math.abs(projPnl).toFixed(2)} ({fmt.pct(estReturn)})</span>
        </div>
        <div className="calc-stat">
          <span className="hint">Typical Daily Error Band</span>
          <b>±₹{riskBand.toFixed(2)}</b>
          <span className="hint">based on {fmt.num(typicalErrPct, 2)}% avg backtest error</span>
        </div>
      </div>
    </section>
  );
}

/* ───────────── Screener ───────────── */
export function ScreenerView({ tickers, watch, selected, onSelect }) {
  const [sortKey, setSortKey] = useState("prob_up");
  const [asc, setAsc] = useState(false);

  const toggleSort = (k) => {
    if (sortKey === k) setAsc((a) => !a);
    else { setSortKey(k); setAsc(k === "ticker"); }
  };

  const rows = useMemo(() => {
    const mapped = tickers.map((t) => {
      const w = watch[t.ticker];
      const price = w?.price ?? t.live_price ?? t.last_close;
      const chg = w?.change_pct ?? t.live_change_pct ?? t.change_pct;
      const p = t.prediction;
      const s = t.sentiment;
      const sentScore = s ? (s.latest_count ? s.latest : s.week) : null;
      return {
        ticker: t.ticker,
        name: t.name,
        price,
        chg,
        target: p?.price ?? null,
        ret: p?.return_pct ?? null,
        prob_up: p?.prob_up ?? null,
        conf: p?.confidence ?? null,
        sentScore,
        sentLabel: s ? (s.latest_count ? s.latest_label : s.week_label) : null,
      };
    });
    mapped.sort((a, b) => {
      const av = a[sortKey];
      const bv = b[sortKey];
      if (av == null && bv == null) return 0;
      if (av == null) return 1;
      if (bv == null) return -1;
      const cmp = typeof av === "string" ? av.localeCompare(bv) : av - bv;
      return asc ? cmp : -cmp;
    });
    return mapped;
  }, [tickers, watch, sortKey, asc]);

  const head = (k, label) => (
    <th className="sort-th" onClick={() => toggleSort(k)}>
      {label} {sortKey === k ? (asc ? "↑" : "↓") : ""}
    </th>
  );

  return (
    <section className="glass card">
      <div className="between" style={{ marginBottom: 10, flexWrap: "wrap", gap: 8 }}>
        <div>
          <h3>Watchlist Screener</h3>
          <span className="hint">Click any column header to rank stocks, or click a row to inspect its full AI breakdown</span>
        </div>
        <span className="pill accent">{tickers.length} Tracked Equities</span>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              {head("ticker", "Stock")}
              {head("price", "Live Price")}
              {head("chg", "Day %")}
              {head("target", "Target Close")}
              {head("ret", "Est. Move")}
              {head("prob_up", "Bullish Odds")}
              <th>Signal</th>
              {head("sentScore", "News Mood")}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const bias = r.prob_up != null ? signalBias(r.prob_up) : null;
              return (
                <tr key={r.ticker} className={`screener-row ${r.ticker === selected ? "active" : ""}`} onClick={() => onSelect(r.ticker)}>
                  <td>
                    <b>{r.ticker.replace(/\.(NS|BO)$/, "")}</b>
                    <div className="hint">{r.name}</div>
                  </td>
                  <td>{fmt.price(r.price)}</td>
                  <td className={dirClass(r.chg)}>{fmt.pct(r.chg)}</td>
                  <td>{fmt.price(r.target)}</td>
                  <td className={dirClass(r.ret)}>{fmt.pct(r.ret)}</td>
                  <td>{r.prob_up != null ? `${Math.round(r.prob_up * 100)}%` : "—"}</td>
                  <td>{bias ? <span className={`pill ${bias.cls}`}>{bias.label}</span> : "—"}</td>
                  <td>
                    {r.sentLabel ? (
                      <span className={`pill ${r.sentLabel.replace(" ", "-")}`}>
                        {r.sentLabel} ({r.sentScore >= 0 ? "+" : ""}{fmt.num(r.sentScore)})
                      </span>
                    ) : "—"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function LiveTracker({ p, quote, lastClose }) {
  const sofar = (quote.price / lastClose - 1) * 100;
  const agree = (sofar >= 0) === (p.prob_up >= 0.5);
  const toTarget = p.price - quote.price;
  return (
    <section className="glass card tracker">
      <div className="between">
        <h3>Intraday Tracker: AI Forecast vs Live Price</h3>
        <span className={`pill ${agree ? "up" : "down"}`}>{agree ? "Tracking On-Direction" : "Diverging Today"}</span>
      </div>
      <div className="tracker-grid">
        <div><span className="hint">Target Close</span><b>{fmt.price(p.price)}</b><span className={p.direction}>{fmt.pct(p.return_pct)}</span></div>
        <div><span className="hint">Live Price</span><b>{fmt.price(quote.price)}</b><span className={dirClass(sofar)}>{fmt.pct(sofar)}</span></div>
        <div><span className="hint">Distance to Target</span><b>{toTarget >= 0 ? "+" : "−"}₹{Math.abs(toTarget).toFixed(2)}</b><span className="hint">updates every 15s</span></div>
      </div>
    </section>
  );
}

/* ───────────── Chart ───────────── */
const TEST_WINDOWS = [
  { key: "All", days: Infinity },
  { key: "3M", days: 63 },
  { key: "1M", days: 21 },
];

export function ChartView({ data }) {
  const [keys, setKeys] = useState(["actual", "lstm_full", "persistence"]);
  const [testWin, setTestWin] = useState("All");
  const toggle = (k) => setKeys((cur) => (cur.includes(k) ? cur.filter((x) => x !== k) : [...cur, k]));
  const available = SERIES.filter((s) => data.test_series[0] && s.key in data.test_series[0]);
  const slicedTest = useMemo(() => {
    const w = TEST_WINDOWS.find((x) => x.key === testWin) || TEST_WINDOWS[0];
    return w.days === Infinity ? data.test_series : data.test_series.slice(-w.days);
  }, [data.test_series, testWin]);
  const winStats = useMemo(() => {
    const valid = slicedTest.filter((d) => d.actual != null && d.lstm_full != null);
    if (!valid.length) return null;
    const mae = valid.reduce((a, d) => a + Math.abs(d.actual - d.lstm_full), 0) / valid.length;
    return { n: valid.length, mae };
  }, [slicedTest]);

  return (
    <>
      <InteractiveCandles history={data.history} defaultTf="1Y" allowAll title="Price & Moving Average" />
      <section className="glass solid card">
        <div className="chart-toolbar">
          <div>
            <h3>Historical Backtest: Forecast vs Actual</h3>
            <span className="hint">
              Out-of-sample test window:{" "}
              {slicedTest.length
                ? `${fmt.date(slicedTest[0].date)} – ${fmt.date(slicedTest[slicedTest.length - 1].date)}`
                : `${fmt.date(data.model.test_start)} – ${fmt.date(data.model.test_end)}`}
              {winStats ? ` · ${winStats.n} sessions · avg error ₹${fmt.num(winStats.mae)}` : ""}
            </span>
          </div>
          <div className="tf-pills" role="group" aria-label="Backtest zoom">
            {TEST_WINDOWS.map((w) => (
              <button key={w.key} className={`tf-btn ${testWin === w.key ? "active" : ""}`} onClick={() => setTestWin(w.key)}>{w.key === "All" ? "All Test" : `Last ${w.key}`}</button>
            ))}
          </div>
        </div>
        <p className="hint" style={{ marginTop: 0 }}>Compare how closely the AI tracked real closing prices on days it had never seen during training.</p>
        <CompareChart series={slicedTest} keys={keys} />
        <div className="legend">
          {available.map((s) => (
            <button key={s.key} className={`tab ${keys.includes(s.key) ? "active" : ""}`} onClick={() => toggle(s.key)} style={{ padding: "4px 10px" }}>
              <i style={{ background: s.color }} />{s.label}
            </button>
          ))}
        </div>
      </section>
      <section className="glass solid card">
        <div className="between" style={{ flexWrap: "wrap", gap: 8 }}>
          <h3>Daily News Sentiment History</h3>
          <span className="hint">Green = positive news · Red = negative news · Gaps = no coverage</span>
        </div>
        <SentimentBars history={data.history} />
      </section>
    </>
  );
}

/* ───────────── News ───────────── */
function NewsItem({ n }) {
  return (
    <a className="news-item" href={n.link} target="_blank" rel="noreferrer noopener">
      <span className="t">{n.title}</span>
      <span className={`pill ${n.label}`}>{n.label} {n.sentiment >= 0 ? "+" : ""}{fmt.num(n.sentiment)}</span>
      <span className="m">{n.source || "Financial News"} · {fmt.ago(n.published)}</span>
    </a>
  );
}

const NEWS_PAGE = 15;

export function NewsView({ data }) {
  const [filter, setFilter] = useState("all");
  const [sort, setSort] = useState("newest");
  const [query, setQuery] = useState("");
  const [shown, setShown] = useState(NEWS_PAGE);
  useEffect(() => { setShown(NEWS_PAGE); }, [filter, sort, query, data]);
  const counts = useMemo(() => data.news.reduce((a, n) => ({ ...a, [n.label]: (a[n.label] || 0) + 1 }), {}), [data]);
  const q = query.trim().toLowerCase();
  const items = useMemo(() => {
    const filtered = data.news.filter((n) => (
      (filter === "all" || n.label === filter)
      && (!q || n.title.toLowerCase().includes(q) || (n.source || "").toLowerCase().includes(q))
    ));
    if (sort === "pos") return [...filtered].sort((a, b) => (b.sentiment ?? 0) - (a.sentiment ?? 0));
    if (sort === "neg") return [...filtered].sort((a, b) => (a.sentiment ?? 0) - (b.sentiment ?? 0));
    return filtered;
  }, [data.news, filter, sort, q]);
  const visible = items.slice(0, shown);
  return (
    <section className="glass card">
      <div className="between" style={{ marginBottom: 10, flexWrap: "wrap", gap: 12 }}>
        <div>
          <h3>News Intelligence ({items.length}{items.length !== data.news.length ? ` of ${data.news.length}` : ""})</h3>
          <span className="hint">Scored by {data.sentiment.engine === "finbert" ? "FinBERT Financial AI" : "VADER"} · refreshed every 15 min{data.news_updated_at ? ` · updated ${fmt.ago(data.news_updated_at)}` : ""}</span>
        </div>
        <div className="news-controls">
          <input
            type="search"
            className="news-search"
            placeholder="Search headlines or source…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="Search headlines"
          />
          <select className="sort-select" value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Sort headlines">
            <option value="newest">Sort: Newest</option>
            <option value="pos">Sort: Most Positive</option>
            <option value="neg">Sort: Most Negative</option>
          </select>
          <div className="filters">
            {["all", "positive", "neutral", "negative"].map((f) => (
              <button key={f} className={`tab ${filter === f ? "active" : ""}`} onClick={() => setFilter(f)}>
                {f} {f !== "all" && <span className="hint">({counts[f] || 0})</span>}
              </button>
            ))}
          </div>
        </div>
      </div>
      <SentimentBreakdown news={data.news} />
      <div className="news-list" style={{ marginTop: 14 }}>
        {visible.map((n) => <NewsItem key={n.link + n.title} n={n} />)}
        {!items.length && <p className="hint">No matching headlines found.</p>}
      </div>
      {items.length > NEWS_PAGE && (
        <div className="pager">
          <span className="hint">Showing {visible.length} of {items.length} articles</span>
          <div className="row">
            {visible.length < items.length && (
              <button className="btn" onClick={() => setShown((s) => s + NEWS_PAGE)}>Load 15 More</button>
            )}
            {visible.length < items.length ? (
              <button className="btn" onClick={() => setShown(items.length)}>Show All</button>
            ) : (
              <button className="btn" onClick={() => setShown(NEWS_PAGE)}>Collapse</button>
            )}
          </div>
        </div>
      )}
    </section>
  );
}

/* ───────────── Model ───────────── */
const FRIENDLY_MODELS = {
  lstm_full_cal: "StockSense AI (Calibrated)",
  lstm_full: "StockSense AI (Raw)",
  lstm_price_market: "AI (Price + Market Only)",
  lstm_price_only: "AI (Price Only)",
  gbm: "Gradient Boosting",
  linear: "Linear / Logistic Baseline",
  us_rule: "Follow S&P 500 Rule",
  persistence: "Yesterday's Trend",
};

function edgeBadge(p) {
  if (p == null) return { text: "—", cls: "hint" };
  if (p < 0.01) return { text: `Strong (p=${p < 0.001 ? "<0.001" : fmt.num(p, 3)})`, cls: "up" };
  if (p < 0.05) return { text: `Moderate (p=${fmt.num(p, 3)})`, cls: "up" };
  return { text: `Low (p=${fmt.num(p, 3)})`, cls: "hint" };
}

export function ModelView({ data }) {
  const [scope, setScope] = useState("stock");
  const [techOpen, setTechOpen] = useState(false);
  const { labels, live_model: liveKey } = data.model;
  const pooled = data.model.pooled_metrics;
  const metrics = scope === "all" && pooled ? pooled : data.model.metrics;
  const order = ["lstm_full_cal", "lstm_full", "lstm_price_market", "lstm_price_only", "gbm", "linear", "us_rule", "persistence"].filter((k) => metrics[k]);
  const bestDir = Math.max(...order.map((k) => metrics[k].directional_accuracy));
  const liveMetrics = metrics[liveKey] || {};
  const d = (a, b) => (metrics[a] && metrics[b] ? metrics[a].directional_accuracy - metrics[b].directional_accuracy : null);
  const newsBoost = d("lstm_full", "lstm_price_market");
  const mktBoost = d("lstm_price_market", "lstm_price_only");

  const effects = [
    ["Market Context (Nifty 50, VIX, US Close)", mktBoost],
    ["FinBERT News Sentiment (added on top of market)", newsBoost],
    ["Probability Calibration (calibrated vs raw)", d("lstm_full_cal", "lstm_full")],
    ["StockSense AI vs “Follow S&P 500”", d(liveKey, "us_rule")],
    ["StockSense AI vs “Yesterday's Trend”", d(liveKey, "persistence")],
  ];
  const cmp = data.model.comparisons || {};
  const tr = data.track_record || { n: 0, rows: [] };

  return (
    <>
      <div className="grid cols-3">
        <section className="glass card">
          <h3>AI Win Rate (Backtest) <InfoTip text="Percentage of unseen historical sessions where the live AI correctly predicted whether the stock would close up or down." /></h3>
          <div className="big up">{fmt.num(liveMetrics.directional_accuracy, 1)}%</div>
          <p className="hint">{liveMetrics.n ? `Tested across ${liveMetrics.n.toLocaleString("en-IN")} unseen sessions` : "Out-of-sample evaluation"}</p>
        </section>
        <section className="glass card">
          <h3>High-Conviction Win Rate <InfoTip text="Accuracy on sessions where the AI expressed stronger conviction (P(up) ≥ 55% or ≤ 45%)." /></h3>
          <div className="big">{liveMetrics.confident_accuracy != null ? `${fmt.num(liveMetrics.confident_accuracy, 1)}%` : "—"}</div>
          <p className="hint">{liveMetrics.confident_coverage != null ? `Applies to ${Math.round(liveMetrics.confident_coverage)}% of trading days` : "Filtered to higher-conviction calls"}</p>
        </section>
        <section className="glass card">
          <h3>Live Track Record</h3>
          <div className="big">{tr.n ? `${tr.accuracy}%` : "Building…"}</div>
          <p className="hint">{tr.n ? `${tr.hits} of ${tr.n} settled calls right · avg error ₹${fmt.num(tr.mae)}` : "Automatically scored as sessions close"}</p>
        </section>
      </div>

      <section className="glass card">
        <div className="between" style={{ flexWrap: "wrap", gap: 8 }}>
          <h3>Recent Live Forecasts vs Actual Close</h3>
          <span className="hint">{tr.n ? `${tr.hits} Hits · ${tr.n - tr.hits} Misses · avg price error ₹${fmt.num(tr.mae)}` : "Pending session close"}</span>
        </div>
        {tr.rows.length ? (
          <div className="table-wrap" style={{ marginTop: 8 }}>
            <table>
              <thead><tr><th>Session Date</th><th>Outlook Type</th><th>Bullish Odds</th><th>Target Price</th><th>Actual Close</th><th>Outcome</th></tr></thead>
              <tbody>
                {tr.rows.map((r) => (
                  <tr key={r.for_date}>
                    <td>{fmt.date(r.for_date)}</td>
                    <td>{r.status === "final" ? "Final" : "Early"}</td>
                    <td>{Math.round(r.prob_up * 100)}%</td>
                    <td>{fmt.price(r.pred_price)}</td>
                    <td>{r.actual != null ? fmt.price(r.actual) : "Pending"}</td>
                    <td>
                      {r.hit == null ? <span className="pill neutral">Pending</span>
                        : r.hit ? <span className="pill up">Hit</span>
                        : <span className="pill down">Miss</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className="hint">No live forecasts logged yet.</p>}
      </section>

      <section className="glass card">
        <button className="accordion-btn" onClick={() => setTechOpen((o) => !o)} aria-expanded={techOpen}>
          <div>
            <h3>Technical Benchmarks &amp; Statistics</h3>
            <span className="hint">Walk-forward backtest table, baseline comparisons, feature ablation, and probability calibration</span>
          </div>
          <span className="pill accent">{techOpen ? "Hide Details ▲" : "Show Details ▼"}</span>
        </button>

        {techOpen && (
          <div style={{ marginTop: 20, display: "flex", flexDirection: "column", gap: 20 }}>
            <div>
              <div className="between" style={{ flexWrap: "wrap", gap: 8 }}>
                <h3>Walk-Forward Comparison</h3>
                {pooled && (
                  <div className="filters">
                    <button className={`tab ${scope === "stock" ? "active" : ""}`} onClick={() => setScope("stock")}>This Stock</button>
                    <button className={`tab ${scope === "all" ? "active" : ""}`} onClick={() => setScope("all")}>All Stocks Pooled</button>
                  </div>
                )}
              </div>
              <p className="hint">
                {scope === "all" ? "All watchlist stocks combined" : `${data.model.n_test} out-of-sample sessions`}, {fmt.date(data.model.test_start)} – {fmt.date(data.model.test_end)}.
                Models are strictly retrained prior to each block with zero future data leakage.
              </p>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Model</th>
                      <th>Win Rate</th>
                      <th>Statistical Edge <InfoTip text="Binomial p-value against a 50/50 coin flip. Lower p means stronger evidence of real predictive signal." /></th>
                      <th>High-Conviction</th>
                      <th>RMSE{scope === "all" ? "" : " (₹)"}</th>
                      <th>MAE{scope === "all" ? "" : " (₹)"}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {order.map((k) => {
                      const m = metrics[k];
                      const edge = edgeBadge(m.p_value);
                      return (
                        <tr key={k} className={m.directional_accuracy === bestDir ? "best" : ""}>
                          <td>{FRIENDLY_MODELS[k] || labels[k]}</td>
                          <td className={m.directional_accuracy === bestDir ? "up" : ""}>{fmt.num(m.directional_accuracy, 1)}%</td>
                          <td className={edge.cls}>{edge.text}</td>
                          <td>{m.confident_accuracy != null ? `${fmt.num(m.confident_accuracy, 1)}% (${Math.round(m.confident_coverage)}% days)` : "—"}</td>
                          <td>{fmt.num(m.rmse)}</td>
                          <td>{fmt.num(m.mae)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="grid cols-2">
              <div>
                <h3>Accuracy Comparison</h3>
                <p className="hint">Vertical marker indicates 50% (random coin flip).</p>
                {order.map((k) => (
                  <div className="bar-row" key={k}>
                    <span>{FRIENDLY_MODELS[k] || labels[k]}</span>
                    <div className="bar-track">
                      <div className="bar-fill" style={{ width: `${metrics[k].directional_accuracy}%` }} />
                      <span className="mark" style={{ left: "50%" }} />
                    </div>
                    <span style={{ textAlign: "right" }}>{fmt.num(metrics[k].directional_accuracy, 1)}%</span>
                  </div>
                ))}
              </div>
              <div>
                <h3>Signal Contribution (Percentage Points)</h3>
                <p className="hint">How each data source changes directional accuracy on the test set.</p>
                {effects.map(([name, v]) => (
                  <div className="between effect" key={name}>
                    <span>{name}</span>
                    <b className={v == null ? "" : v >= 0 ? "up" : "down"}>{v == null ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(1)} pts`}</b>
                  </div>
                ))}
                {cmp.us_rule && (
                  <p className="hint" style={{ marginTop: 10 }}>
                    Paired McNemar test (pooled out-of-sample), AI vs “Follow S&amp;P 500”: p = {fmt.num(cmp.us_rule?.p_value, 3)}
                    {cmp.us_rule.p_value < 0.05 ? " (statistically significant)" : " (not statistically significant)"}.
                  </p>
                )}
                <dl className="kv">
                  <dt>Model Version</dt><dd>{data.model.version || "—"}</dd>
                  {data.model.n_test != null && <><dt>Test Sessions with News</dt><dd>{data.model.test_days_with_news} / {data.model.n_test}</dd></>}
                  <dt>Look-back Window</dt><dd>{data.model.window} trading days</dd>
                  <dt>Architecture</dt><dd>{data.model.ensemble}-seed LSTM ensemble (pooled)</dd>
                  <dt>Training Samples</dt><dd>{data.model.n_train?.toLocaleString("en-IN")}</dd>
                  <dt>Last Trained</dt><dd>{fmt.date(data.model.trained_at)}</dd>
                </dl>
              </div>
            </div>

            {data.model.reliability?.calibrated?.length > 0 && <Reliability rel={data.model.reliability} />}
          </div>
        )}
      </section>
    </>
  );
}

/* Calibration (reliability) chart: predicted P(up) vs how often it actually went up */
function Reliability({ rel }) {
  const W = 340, H = 230, P = 46;
  const lo = 0.3, hi = 0.7;
  const x = (v) => P + ((Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo)) * (W - 2 * P);
  const y = (v) => H - P - ((Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo)) * (H - 2 * P);
  const line = (pts) => pts.map((b, i) => `${i ? "L" : "M"}${x(b.mean_pred).toFixed(1)},${y(b.observed).toFixed(1)}`).join(" ");
  const ticks = [0.3, 0.4, 0.5, 0.6, 0.7];
  return (
    <div>
      <div className="between" style={{ flexWrap: "wrap", gap: 8 }}>
        <h3>Confidence Calibration</h3>
        <span className="legend" style={{ marginTop: 0 }}>
          <span><i style={{ background: "#8b5cf6" }} />Calibrated AI</span>
          <span><i style={{ background: "#94a3b8" }} />Raw LSTM</span>
        </span>
      </div>
      <p className="hint">Shows how well predicted probabilities match real outcomes. Closer to the dashed diagonal means better-calibrated odds (e.g., 60% bullish actually closes up ~60% of the time).</p>
      <svg viewBox={`0 0 ${W} ${H}`} className="reliability" role="img" aria-label="Confidence calibration chart">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={x(t)} x2={x(t)} y1={P} y2={H - P} stroke="rgba(255,255,255,.06)" />
            <line x1={P} x2={W - P} y1={y(t)} y2={y(t)} stroke="rgba(255,255,255,.06)" />
            <text x={x(t)} y={H - P + 14} fill="#6b7390" fontSize="9" textAnchor="middle">{Math.round(t * 100)}%</text>
            <text x={P - 6} y={y(t) + 3} fill="#6b7390" fontSize="9" textAnchor="end">{Math.round(t * 100)}%</text>
          </g>
        ))}
        <line x1={x(lo)} y1={y(lo)} x2={x(hi)} y2={y(hi)} stroke="rgba(255,255,255,.35)" strokeDasharray="4 4" />
        <path d={line(rel.raw)} fill="none" stroke="#94a3b8" strokeWidth="1.5" />
        {rel.raw.map((b, i) => <circle key={`r${i}`} cx={x(b.mean_pred)} cy={y(b.observed)} r="3" fill="#94a3b8" />)}
        <path d={line(rel.calibrated)} fill="none" stroke="#8b5cf6" strokeWidth="2" />
        {rel.calibrated.map((b, i) => <circle key={`c${i}`} cx={x(b.mean_pred)} cy={y(b.observed)} r="4" fill="#8b5cf6"><title>{`predicted ${Math.round(b.mean_pred * 100)}% → actual ${Math.round(b.observed * 100)}% (${b.n} sessions)`}</title></circle>)}
        <text x={W / 2} y={H - 4} fill="#9aa3ba" fontSize="10" textAnchor="middle">predicted bullish odds</text>
        <text x={10} y={H / 2} fill="#9aa3ba" fontSize="10" textAnchor="middle" transform={`rotate(-90 10 ${H / 2})`}>actual up rate</text>
      </svg>
    </div>
  );
}

/* ───────────── About ───────────── */
export function About() {
  return (
    <section className="glass card prose">
      <h3>About StockSense</h3>
      <h2>How It Works</h2>
      <p>StockSense delivers next-session closing price estimates and calibrated directional probabilities for NSE-listed equities. It fuses price action, global market context, and real-time financial news sentiment into a unified multi-task neural forecasting pipeline.</p>
      <h2>Daily Forecast Cycle (IST)</h2>
      <p><b>16:00 (Post-Close)</b>: Publishes an <i>Early Outlook</i> for the upcoming trading day. <b>08:40 (Pre-Market)</b>: Publishes the <i>Final Outlook</i> incorporating overnight US market closes (S&amp;P 500, Nasdaq) and morning news up to 09:00 IST. <b>09:15–15:30</b>: Tracks the live market against the target and automatically scores accuracy at market close.</p>
      <h2>Signals &amp; Methodology</h2>
      <p><b>Price Action</b>: Multi-horizon returns, RSI, MACD, moving-average deviations, realized volatility, and volume. <b>Global Context</b>: Nifty 50, India VIX, S&amp;P 500, and Nasdaq. <b>News Intelligence</b>: Financial headlines scored by FinBERT (a transformer language model fine-tuned on financial text), aggregated into sentiment polarity, coverage volume, and 3-day momentum.</p>
      <p>A 3-seed pooled "wide &amp; deep" LSTM ensemble reads a 30-session sequence alongside a direct skip connection for same-day market signals, outputting both expected % return and calibrated P(up). Every evaluation uses strict walk-forward backtesting with zero future leakage.</p>
      <div className="disclaimer" style={{ marginTop: 18 }}>
        Disclaimer: StockSense is an academic and research platform. All forecasts are statistical estimates and must not be construed as investment or financial advice.
      </div>
      <p className="hint" style={{ marginTop: 14 }}>
        StockSense v3.0 · B.Tech CSE (AI), SSIPMT Raipur · Charts powered by{" "}
        <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer noopener">TradingView Lightweight Charts™</a>
      </p>
    </section>
  );
}
