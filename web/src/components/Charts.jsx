import { useEffect, useRef } from "react";
import { createChart, CrosshairMode } from "lightweight-charts";

const C = {
  text: "#9aa3ba",
  grid: "rgba(255,255,255,0.05)",
  border: "rgba(255,255,255,0.1)",
  up: "#22c55e",
  down: "#f43f5e",
  accent: "#8b5cf6",
  accent2: "#22d3ee",
  amber: "#f59e0b",
  white: "rgba(255,255,255,0.85)",
  muted: "rgba(148,163,184,0.7)",
};
const IST = 19800; // seconds offset so intraday axis shows Indian time

function baseOptions(extra = {}) {
  return {
    autoSize: true,
    // TradingView attribution is shown on the About page instead of inside every chart
    layout: { background: { type: "solid", color: "transparent" }, textColor: C.text, fontFamily: "Inter, system-ui, sans-serif", attributionLogo: false },
    grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } },
    rightPriceScale: { borderColor: C.border, scaleMargins: { top: 0.08, bottom: 0.1 } },
    timeScale: { borderColor: C.border, fixLeftEdge: true, fixRightEdge: true },
    crosshair: { mode: CrosshairMode.Normal },
    // let the mouse wheel scroll the page; drag to pan, pinch / axis-drag to zoom
    handleScroll: { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
    handleScale: { mouseWheel: false, pinch: true, axisPressedMouseMove: true, axisDoubleClickReset: true },
    ...extra,
  };
}

/** Mount a chart, let `setup(chart)` add series; rebuild when deps change. */
function useChart(setup, deps) {
  const ref = useRef(null);
  useEffect(() => {
    if (!ref.current) return undefined;
    const chart = createChart(ref.current, baseOptions());
    setup(chart);
    chart.timeScale().fitContent();
    return () => chart.remove();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return ref;
}

export function CandleChart({ history, showSma = true, showVol = true }) {
  const ref = useChart((chart) => {
    const candles = chart.addCandlestickSeries({
      upColor: C.up, downColor: C.down, borderVisible: false, wickUpColor: C.up, wickDownColor: C.down,
    });
    candles.setData(history.map((d) => ({ time: d.date, open: d.open, high: d.high, low: d.low, close: d.close })));
    if (showSma) {
      const sma = chart.addLineSeries({ color: C.amber, lineWidth: 2, priceLineVisible: false, lastValueVisible: false });
      sma.setData(history.filter((d) => d.sma20 != null).map((d) => ({ time: d.date, value: d.sma20 })));
    }
    if (showVol) {
      const vol = chart.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "", lastValueVisible: false, priceLineVisible: false });
      vol.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
      vol.setData(history.map((d) => ({
        time: d.date, value: d.volume,
        color: d.close >= d.open ? "rgba(34,197,94,0.35)" : "rgba(244,63,94,0.35)",
      })));
    }
  }, [history, showSma, showVol]);
  return <div className="chart-box" ref={ref} />;
}

export function AreaChart({ points, small = true, positive = true }) {
  const ref = useChart((chart) => {
    chart.applyOptions({
      rightPriceScale: { visible: !small, borderColor: C.border },
      timeScale: { visible: !small, borderColor: C.border, timeVisible: true },
      grid: { vertLines: { visible: false }, horzLines: { visible: !small, color: C.grid } },
      handleScroll: !small, handleScale: !small,
    });
    const color = positive ? C.up : C.down;
    const s = chart.addAreaSeries({
      lineColor: color, lineWidth: 2,
      topColor: positive ? "rgba(34,197,94,0.30)" : "rgba(244,63,94,0.30)",
      bottomColor: "rgba(0,0,0,0)", priceLineVisible: false,
    });
    s.setData(points);
  }, [points, small, positive]);
  return <div className={`chart-box ${small ? "small" : ""}`} ref={ref} />;
}

export function intradayPoints(series) {
  return series.map((p) => ({ time: p.time + IST, value: p.price }));
}

export const SERIES = [
  { key: "actual", label: "Actual Close", color: C.white, width: 2 },
  { key: "lstm_full", label: "StockSense AI (Full)", color: C.accent, width: 2 },
  { key: "lstm_price_market", label: "AI (Price + Market)", color: C.amber, width: 1 },
  { key: "lstm_price_only", label: "AI (Price Only)", color: C.accent2, width: 1 },
  { key: "persistence", label: "Yesterday's Trend", color: C.muted, width: 1, dashed: true },
];

export function CompareChart({ series, keys = ["actual", "lstm_full", "persistence"] }) {
  const ref = useChart((chart) => {
    SERIES.filter((s) => keys.includes(s.key)).forEach((s) => {
      const line = chart.addLineSeries({
        color: s.color, lineWidth: s.width, lineStyle: s.dashed ? 2 : 0,
        priceLineVisible: false, lastValueVisible: false,
      });
      line.setData(series.filter((d) => d[s.key] != null).map((d) => ({ time: d.date, value: d[s.key] })));
    });
  }, [series, keys.join(",")]);
  return <div className="chart-box" ref={ref} />;
}

export function SentimentBars({ history }) {
  const ref = useChart((chart) => {
    const s = chart.addHistogramSeries({ priceLineVisible: false, lastValueVisible: false, base: 0 });
    s.setData(history.map((d) => ({
      time: d.date,
      value: d.news_count ? d.sentiment : 0,
      color: !d.news_count ? "rgba(0,0,0,0)" : d.sentiment >= 0.05 ? C.up : d.sentiment <= -0.05 ? C.down : C.muted,
    })));
  }, [history]);
  return <div className="chart-box small" ref={ref} />;
}

export function Gauge({ value }) {
  const v = Math.max(-1, Math.min(1, value ?? 0));
  const angle = Math.PI * (1 - (v + 1) / 2);
  const cx = 100, cy = 100, r = 80;
  const x = cx + r * Math.cos(angle);
  const y = cy - r * Math.sin(angle);
  const cls = v >= 0.05 ? "up" : v <= -0.05 ? "down" : "neutral";
  return (
    <div className="gauge">
      <svg viewBox="0 0 200 118" role="img" aria-label={`Sentiment ${v.toFixed(2)} on a scale from -1 to 1`}>
        <defs>
          <linearGradient id="g-sent" x1="0" x2="1">
            <stop offset="0%" stopColor="#f43f5e" />
            <stop offset="50%" stopColor="#94a3b8" />
            <stop offset="100%" stopColor="#22c55e" />
          </linearGradient>
        </defs>
        <path d="M20 100 A80 80 0 0 1 180 100" fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="16" strokeLinecap="round" />
        <path d="M20 100 A80 80 0 0 1 180 100" fill="none" stroke="url(#g-sent)" strokeWidth="10" strokeLinecap="round" opacity="0.9" />
        <line x1={cx} y1={cy} x2={x} y2={y} stroke="white" strokeWidth="2.5" strokeLinecap="round" opacity="0.85" />
        <circle cx={x} cy={y} r="7" fill="#0b1020" stroke="white" strokeWidth="3" />
        <circle cx={cx} cy={cy} r="4" fill="white" />
        <text x="18" y="116" fill="#6b7390" fontSize="10">−1</text>
        <text x="174" y="116" fill="#6b7390" fontSize="10">+1</text>
      </svg>
      <div className={`val ${cls}`}>{v >= 0 ? "+" : ""}{v.toFixed(2)}</div>
    </div>
  );
}
