import { useEffect, useMemo, useState } from "react";
import Layout from "../components/Layout";
import { apiGet, fmtPct, fmtPrice, fmtTime, pnlClass, statusLabel, rawPct } from "../lib/api";

// localStorage key the leverage override lives under — set from the
// Settings page (2026-10-31: the control itself moved there), read here
// to recompute the Avg. Return stat at a custom leverage client-side.
const LEVERAGE_OVERRIDE_KEY = "pyquant_leverage_override";

// Mirrors pyquant_signal_math.LEVERAGE_DEFAULT (10) — every stored
// realized_pnl_pct value was computed with exactly this leverage baked
// in (pyq_p4.py's _check_signal_only_closes() calls outcome_pct() with
// no explicit leverage arg, so it always uses this default — confirmed
// by reading that call site directly, not assumed). Hardcoded here
// rather than fetched: it's a stable, rarely-changed constant, and
// adding a round trip just to read one number isn't worth it. If it's
// ever changed in pyquant_signal_math.py, update this too.
const SYSTEM_LEVERAGE = 10;

// 2026-11-13 (owner UI request): new Dashboard card with a trailing-
// window selector (24H/2D/7D/2W/1M/ALL), distinct from the existing
// fixed-window "Avg. Return (recent)" tile above — hits the new
// GET /api/dashboard/returns?window=... endpoint on every selection
// change rather than refetching the whole dashboard payload.
const RETURNS_WINDOWS = [
  ["24h", "24H"], ["2d", "2D"], ["7d", "7D"], ["2w", "2W"], ["1m", "1M"], ["all", "ALL"],
];

function ReturnsWindowCard() {
  const [window_, setWindow] = useState("24h");
  const [compounded, setCompounded] = useState(false);
  const [res, setRes] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let cancelled = false;
    apiGet("/dashboard/returns", { window: window_ })
      .then((d) => { if (!cancelled) { setRes(d); setError(null); } })
      .catch((e) => { if (!cancelled) setError(e.message); });
    return () => { cancelled = true; };
  }, [window_]);

  // 2026-11-25: COMP toggles between the additive sum (sum of each
  // trade's own % return — what a flat/reset stake per trade actually
  // produced) and the geometric/compounded figure (prod(1+r) - 1 — what
  // the same sequence of returns would do applied to a real, growing
  // wallet balance). See the 2026-11-23 audit doc's Finding 3 for why
  // these differ and neither is simply "the bug" — additive is correct
  // for today's SIGNAL_ONLY_MODE flat-balance reality; compounded is
  // what the number becomes once live sizes trades off a real balance.
  const pct = compounded ? (res?.compounded_pnl_pct ?? null) : (res?.cumulative_pnl_pct ?? null);

  return (
    <div className="card">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 6 }}>
        <h3 style={{ margin: 0 }}>Returns (%)</h3>
        <div style={{ display: "flex", gap: 4 }}>
          <button
            type="button"
            onClick={() => setCompounded((c) => !c)}
            title={compounded
              ? "Showing compounded (geometric) return — click for additive (sum of each trade's %)"
              : "Showing additive (sum of each trade's %) — click for compounded (geometric) return"}
            className="dropdown-select"
            style={{
              fontSize: 10, padding: "3px 6px", cursor: "pointer",
              fontWeight: 600,
              background: compounded ? "var(--accent, #3ddc84)" : undefined,
              color: compounded ? "#06281a" : undefined,
            }}
          >
            COMP
          </button>
          <select
            className="dropdown-select"
            style={{ fontSize: 11, padding: "3px 6px" }}
            value={window_}
            onChange={(e) => setWindow(e.target.value)}
          >
            {RETURNS_WINDOWS.map(([val, label]) => (
              <option key={val} value={val}>{label}</option>
            ))}
          </select>
        </div>
      </div>
      {error ? (
        <div className="stat-label" style={{ color: "var(--red)" }}>—</div>
      ) : (
        <>
          <div className={`stat-value ${pnlClass(pct ?? 0)}`}>{pct !== null ? fmtPct(pct) : "—"}</div>
          <div className="stat-label">
            {res ? `${res.trade_count} trade${res.trade_count === 1 ? "" : "s"}${res.win_rate_pct != null ? ` · ${res.win_rate_pct.toFixed(1)}% win` : ""} · ${compounded ? "compounded" : "additive"}` : "loading…"}
          </div>
        </>
      )}
    </div>
  );
}

export default function Dashboard() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [leverageInput, setLeverageInput] = useState("");

  useEffect(() => {
    let cancelled = false;
    apiGet("/dashboard")
      .then((d) => { if (!cancelled) setData(d); })
      .catch((e) => { if (!cancelled) setError(e.message); });
    try {
      const stored = window.localStorage.getItem(LEVERAGE_OVERRIDE_KEY);
      if (stored) setLeverageInput(stored);
    } catch { /* localStorage unavailable (private window, etc.) — override just stays off */ }
    return () => { cancelled = true; };
  }, []);

  const lev = (() => {
    const v = parseFloat(leverageInput);
    return v && v > 0 ? v : SYSTEM_LEVERAGE;
  })();
  const usingOverride = lev !== SYSTEM_LEVERAGE;

  const heartbeat = useMemo(() => {
    if (!data) return null;
    const age = data.cron_age_seconds;
    if (age === null || age === undefined) {
      return {
        color: "var(--text-faint)",
        text: "No cron tick recorded yet — either the engine hasn't run since this field was added, or it isn't running. Check the GitHub Actions run history.",
      };
    }
    const mins = Math.floor(age / 60);
    if (age < 360) {
      return { color: "#3ddc84", text: `● Live — last tick ${mins < 1 ? "under a minute" : mins + " min"} ago` };
    }
    if (age < 900) {
      return { color: "#f5a623", text: `● Stale — last tick ${mins} min ago (expected every ~5 min)` };
    }
    return { color: "#e5484d", text: `● Not reporting — last tick ${mins} min ago. Check the GitHub Actions run history.` };
  }, [data]);

  // Recomputed (if a leverage override is active) from the SAME rows the
  // backend's avg_pnl_pct_recent covers — but only the ones also
  // returned in recent_closed (10 of up to 200), since that's all this
  // page has entry/outcome prices for. Labeled accordingly so the scope
  // difference is never silently hidden.
  const closedWithPct = useMemo(() => {
    if (!data) return [];
    return data.recent_closed
      .map((s) => rawPct(s.side, s.entry_price, s.outcome_price))
      .filter((v) => v !== null);
  }, [data]);
  const avgRaw = closedWithPct.length
    ? closedWithPct.reduce((a, b) => a + b, 0) / closedWithPct.length
    : null;
  const avgLeveraged = avgRaw !== null ? avgRaw * lev : null;

  // Average Return is percent-only, always — never falls back to a USD
  // figure (standing rule, 2026-10-31: "never ever again display $").
  // Missing/zero % data both render as "0%" via fmtPct(0), not a dash.
  let pnlValue = fmtPct(0), pnlCls = "";
  if (data) {
    if (usingOverride && avgLeveraged !== null) {
      pnlValue = fmtPct(avgLeveraged);
      pnlCls = pnlClass(avgLeveraged);
    } else {
      const v = data.avg_pnl_pct_recent ?? 0;
      pnlValue = fmtPct(v);
      pnlCls = pnlClass(v);
    }
  }

  return (
    <Layout title="Dashboard" footer="Data refreshes on page load. Trading toggle takes effect on the next scheduled hourly cycle.">
      {error && (
        <div className="banner error">
          Could not reach the API ({error}). Check that the backend is deployed and PYQUANT_API_BASE / the /api rewrite is configured.
        </div>
      )}

      <div className="card" style={{ marginBottom: 16 }}>
        <h3>Engine Heartbeat</h3>
        <div className="stat-label" style={heartbeat ? { color: heartbeat.color } : undefined}>
          {heartbeat ? heartbeat.text : "Checking…"}
        </div>
      </div>

      <div className="grid cols-5" style={{ marginBottom: 16 }}>
        <div className="card">
          <h3>Open Positions</h3>
          <div className="stat-value">{data ? data.open_positions.length : "—"}</div>
          <div className="stat-label">currently monitored</div>
        </div>
        <div className="card">
          <h3>Avg. Return (recent)</h3>
          <div className={`stat-value ${pnlCls}`}>{pnlValue}</div>
        </div>
        <ReturnsWindowCard />
        <div className="card">
          <h3>Trading</h3>
          <div className="stat-value">{data ? (data.trading_enabled ? "ON" : "OFF") : "—"}</div>
          <div className="stat-label">{data ? `${data.mode.toUpperCase()} mode` : "—"}</div>
        </div>
        <div className="card">
          <h3>Last Run</h3>
          <div className="stat-value">{data && data.last_run ? data.last_run.run_type : "—"}</div>
          <div className="stat-label">
            {data && data.last_run ? fmtTime(data.last_run.finished_at) : "no runs logged yet"}
          </div>
        </div>
      </div>

      <div className="grid cols-2">
        <div className="card">
          <h3>Open Positions</h3>
          <table>
            <thead>
              <tr><th>Symbol</th><th>Side</th><th>Entry</th><th>SL</th><th>TP</th><th>Opened</th></tr>
            </thead>
            <tbody>
              {data && data.open_positions.map((s, i) => (
                <tr key={i}>
                  <td className="mono">{s.symbol}</td>
                  <td className={s.side === "BUY" ? "side-buy" : "side-sell"}>{s.side}</td>
                  <td className="mono">{fmtPrice(s.entry_price)}</td>
                  <td className="mono">{fmtPrice(s.sl_price)}</td>
                  <td className="mono">{fmtPrice(s.tp_price)}</td>
                  <td>{fmtTime(s.opened_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {data && data.open_positions.length === 0 && (
            <div className="empty-state">No open positions right now.</div>
          )}
        </div>
        <div className="card">
          <h3>Recently Closed</h3>
          <table>
            <thead>
              <tr><th>Symbol</th><th>Side</th><th>Outcome</th><th>PnL</th><th>Closed</th></tr>
            </thead>
            <tbody>
              {data && data.recent_closed.map((s, i) => {
                const raw = rawPct(s.side, s.entry_price, s.outcome_price);
                const displayPct = usingOverride && raw !== null
                  ? raw * lev
                  : (s.realized_pnl_pct !== null && s.realized_pnl_pct !== undefined ? s.realized_pnl_pct : null);
                return (
                  <tr key={i}>
                    <td className="mono">{s.symbol}</td>
                    <td className={s.side === "BUY" ? "side-buy" : "side-sell"}>{s.side}</td>
                    <td><span className={`pill ${s.status}`}>{statusLabel(s.status)}</span></td>
                    <td className={pnlClass(displayPct ?? 0)}>
                      {fmtPct(displayPct ?? 0)}
                    </td>
                    <td>{fmtTime(s.closed_at)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {data && data.recent_closed.length === 0 && (
            <div className="empty-state">No closed signals logged yet.</div>
          )}
        </div>
      </div>
    </Layout>
  );
}
