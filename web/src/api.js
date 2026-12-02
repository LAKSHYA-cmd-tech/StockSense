export const store = {
  get: (k) => { try { return localStorage.getItem(k); } catch { return null; } },
  set: (k, v) => { try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch { /* ignore */ } },
};

async function request(path, { method = "GET", body, admin = false } = {}) {
  const headers = {};
  if (body) headers["Content-Type"] = "application/json";
  if (admin) headers["X-API-Key"] = store.get("adminKey") || "";
  const res = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  if (!res.ok) {
    let msg = `${res.status}`;
    try { msg = (await res.json()).detail || msg; } catch { /* ignore */ }
    const err = new Error(msg);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

export const IS_STATIC = import.meta.env.VITE_STATIC_DEMO === "1";

const staticErr = () => Promise.reject(
  new Error("Static Hugging Face demo is read-only. Clone LAKSHYA-cmd-tech/StockSense for live worker & training controls."),
);

export const api = IS_STATIC ? {
  tickers: () => request("./demo-data/tickers.json"),
  stock: (t) => request(`./demo-data/stock-${encodeURIComponent(t)}.json`),
  market: () => request("./demo-data/market.json"),
  system: () => request("./demo-data/system.json"),
  command: () => staticErr(),
  stream: () => ({ isStatic: true, onopen: null, onerror: null, onmessage: null, close() {} }),
  checkKey: staticErr,
  refresh: staticErr,
  addTicker: staticErr,
  removeTicker: staticErr,
  retrain: staticErr,
  learnNow: staticErr,
  syncNews: staticErr,
} : {
  tickers: () => request("/api/tickers"),
  stock: (t) => request(`/api/stock/${encodeURIComponent(t)}`),
  market: () => request("/api/market"),
  system: () => request("/api/system"),
  command: (id) => request(`/api/commands/${id}`),
  stream: (t) => new EventSource(`/api/stream/${encodeURIComponent(t)}`),
  // admin (X-API-Key)
  checkKey: () => request("/api/admin/check", { admin: true }),
  refresh: (t) => request(`/api/refresh/${encodeURIComponent(t)}`, { method: "POST", admin: true }),
  addTicker: (symbol, name) => request("/api/admin/tickers", { method: "POST", admin: true, body: { symbol, name: name || null } }),
  removeTicker: (t) => request(`/api/admin/tickers/${encodeURIComponent(t)}`, { method: "DELETE", admin: true }),
  retrain: () => request("/api/admin/retrain", { method: "POST", admin: true }),
  learnNow: () => request("/api/admin/learn-now", { method: "POST", admin: true }),
  syncNews: () => request("/api/admin/sync-news", { method: "POST", admin: true }),
};

/** Poll a queued worker command until it finishes (or times out). */
export async function waitForCommand(id, onTick, timeoutMs = 20 * 60_000) {
  const start = Date.now();
  for (;;) {
    const c = await api.command(id).catch(() => null);
    if (c && onTick) onTick(c);
    if (c && (c.status === "done" || c.status === "error")) return c;
    if (Date.now() - start > timeoutMs) return { status: "timeout" };
    await new Promise((r) => setTimeout(r, 3000));
  }
}

export function countdown(iso) {
  if (!iso) return "";
  let s = Math.max(0, Math.round((new Date(iso).getTime() - Date.now()) / 1000));
  const d = Math.floor(s / 86400); s -= d * 86400;
  const h = Math.floor(s / 3600); s -= h * 3600;
  const m = Math.floor(s / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  return `${m}m ${s % 60}s`;
}

export const fmt = {
  price: (v) => (v == null ? "—" : `₹${Number(v).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`),
  pct: (v) => (v == null ? "—" : `${v >= 0 ? "+" : ""}${Number(v).toFixed(2)}%`),
  num: (v, d = 2) => (v == null ? "—" : Number(v).toFixed(d)),
  date: (s) => (s ? new Date(s).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "—"),
  time: (s) => (s ? new Date(typeof s === "number" ? s * 1000 : s).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—"),
  secs: (s) => (s == null ? "—" : s < 60 ? `${s}s` : s < 3600 ? `${Math.round(s / 60)} min` : s < 86400 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86400)} d`),
  ago: (iso) => {
    if (!iso) return "";
    const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
    if (m < 1) return "just now";
    if (m < 60) return `${m} min ago`;
    const h = Math.round(m / 60);
    if (h < 24) return `${h} h ago`;
    return `${Math.round(h / 24)} d ago`;
  },
};
