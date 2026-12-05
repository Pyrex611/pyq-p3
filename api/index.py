"""
api/index.py — PyQuant Control Center backend (API only, as of the
2026-10-29 Next.js migration).

Phase 2 (UI build) gave this file a `StaticFiles` mount that served the
whole frontend itself, under Vercel's Python "Other" framework preset
(`pyproject.toml`'s `[tool.vercel].entrypoint` routed EVERY request to
this one app). Phase 4's Next.js migration (see CLAUDE.md Section 2/3
and PLAN.md's 2026-10-29 entry) replaces that static `web/` frontend
with a proper Next.js app at the repo root (`pages/`, `components/`,
`lib/`) — the former static pages now live at `legacy_web/`, unused,
kept only for reference. This file's job shrank to match: it's an API
only now. Next.js is the Vercel project's detected framework and owns
routing for everything except `/api/*`; `vercel.json`'s rewrite sends
every `/api/*` request to this file (still deployed as a Python
serverless function — Vercel auto-detects the module-level `app` ASGI
object, no `[tool.vercel]` entrypoint config needed for that anymore,
which is why `pyproject.toml` no longer has one). The `StaticFiles`
mount is gone; every route below still matches its exact path as
before, just with no fallthrough static mount after it.

Design choice worth stating explicitly: this API is a READ layer (plus one
narrow, deliberately-scoped write: the trading on/off switch) over
pyquant_state.py's SQLite/Postgres store — the same store pyq_p4.py,
p4_utils.py, walkforward.py and p4_orchestra.py already write to as part of
Phase 1/2. It does NOT hold Binance credentials and does NOT call the
exchange directly. Two reasons:

  1. Safety: this process runs on Vercel, separate from the orchestra
     process that actually trades. Giving a public-facing API direct
     mainnet trading credentials would widen the live trading engine's
     attack surface for no benefit — everything the UI needs (open
     positions, recent signals, run history, which mode is active) is
     already being logged to the shared state store by the trading engine
     itself as of this phase's wiring.
  2. Scope: "testing deferred to integration" / "don't touch the live
     engine casually" has been the standing rule this whole project — this
     file only reads what the engine already writes, plus the one gated,
     intentionally-safe control described in pyquant_state.py's
     is_trading_enabled()/set_trading_enabled() docstring (OFF only stops
     NEW entries; it never touches an already-open position's protection).

Local dev:  uvicorn api.index:app --reload --port 8000  (run from the repo root)
            — the Next.js frontend (`npm run dev`) talks to this over
            `NEXT_PUBLIC_API_BASE`/`window.PYQUANT_API_BASE`, not a proxy;
            see next.config.js's header comment.
Vercel:     this file + pyproject.toml's dependency list is this one
            serverless function. vercel.json now carries the `/api/*`
            rewrite this file needs to receive every API path (see that
            file's own comment) — the earlier "deliberately empty {}"
            note no longer applies now that Next.js, not this file, owns
            general routing; see VERCEL_DEPLOY.md for the historical 404
            this evolved from.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

import traceback

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

# pyquant_state.py lives at the repo root, one level up from api/.
# Vercel's Python runtime sets the working directory to the project root
# already (see "Reading relative files" in Vercel's Python runtime
# docs), but this sys.path line makes `uvicorn api.index:app` work
# identically when run locally from the repo root.
_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

import pyquant_state as state_store  # noqa: E402

app = FastAPI(title="PyQuant Control Center API", version="1.0.0")

# The frontend (Phase 2's deployable static site) calls this API cross-origin
# from its own Vercel project/domain in the common deployment layout (two
# separate Vercel projects: one static, one this API) — same-origin deploys
# work fine too since CORS is a no-op same-origin. Tightened to a specific
# origin via the FRONTEND_ORIGIN env var once that URL is known; "*" is the
# permissive default so local development isn't blocked before it's set.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.environ.get("FRONTEND_ORIGIN", "*")],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


# Found during the 2026-10-20 "502 on /api/backtests with no detail"
# investigation: an uncaught exception that reaches ASGI's own default
# error handling returns an EMPTY body (not a JSON {"detail": ...}),
# which is what made that 502 undiagnosable from the frontend AND from a
# plain GET of the endpoint — there was nothing to read. This repo's own
# `HTTPException(...)` raises (e.g. create_backtest()'s 502/503) already
# carry a real `detail` string and are unaffected by this handler (FastAPI
# routes HTTPException to its own handler first); this one only catches
# whatever still escapes uncaught, and turns it into the same shape
# (`{"detail": "..."}`) instead of a silent crash. Safe to expose here:
# this API never holds exchange credentials (Section 4 of SPEC.md), so a
# stack trace from it can't leak a secret the way one from the engine
# could.
@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={
            "detail": f"{type(exc).__name__}: {exc}",
            "trace": traceback.format_exc(),
        },
    )


# ── Schemas ──────────────────────────────────────────────────────────────

class TradingSwitch(BaseModel):
    enabled: bool


class BacktestRequest(BaseModel):
    """Params the Backtest page's form submits. All optional — a field
    left out means "use walkforward.py's own default for that constant"
    (see kaggle_backtest/run_backtest.py, which only overrides a
    walkforward.py module constant when the matching field here is not
    None)."""
    walk_forward_days: Optional[int] = None
    bayesian_trials: Optional[int] = None
    use_bayesian: Optional[bool] = None
    leverage: Optional[float] = None
    use_atr_sl: Optional[bool] = None
    # 2026-10-31: explicit test-window dates ("YYYY-MM-DD"), an
    # alternative to walk_forward_days — see walkforward.py's
    # START_DATE/END_DATE for how these are resolved. Takes priority
    # over walk_forward_days when start_date is set.
    start_date: Optional[str] = None
    end_date: Optional[str] = None


# ── Health ───────────────────────────────────────────────────────────────

@app.get("/api/health")
def health():
    """Unlike every data endpoint below, this one reports a real DB
    connectivity failure instead of masking it — see
    pyquant_state.db_ping()'s docstring for why that distinction matters
    (added 2026-10-20 after a suspected Vercel-vs-GitHub-Actions
    DATABASE_URL mismatch looked identical to "no data yet" everywhere
    else). Check this first whenever the UI looks disconnected."""
    db = state_store.db_ping()
    return {"ok": db.get("ok", False), "db": db}


# ── Status / mode (Dashboard + ApiKeys screens) ─────────────────────────

def _signal_only_mode() -> bool:
    return os.environ.get("SIGNAL_ONLY_MODE", "false").strip().lower() in ("1", "true", "yes")


@app.get("/api/status")
def get_status():
    """
    Current trading on/off state plus which exchange mode the orchestra
    process is running under. `mode` is read from this API process's own
    PYQUANT_MODE env var as an informational mirror of the orchestra's
    configuration — changing it here does NOT change the orchestra's
    live/paper credentials (see pyquant_state.py's docstring); only
    `trading_enabled` is a real, live-effective control from this API.

    2026-11-03: `mode` can look "stuck on LIVE" from the UI for a purely
    configuration reason, not a bug — PYQUANT_MODE has to be set in TWO
    separate places (VERCEL_DEPLOY.md: `vercel env add PYQUANT_MODE` for
    THIS API process; GITHUB_ACTIONS_SETUP.md Part C: a repo variable for
    the orchestra process) and defaults to "live" here if this API's own
    copy was never set, even if the orchestra's copy is "paper". Also
    surfaces `signal_only_mode` so the UI can say plainly whether ANY
    Binance call can happen right now regardless of live/paper — see
    pyq_p4.py's SIGNAL_ONLY_MODE comment: when true, it overrides
    PYQUANT_MODE/trading_enabled entirely and makes zero exchange calls.
    """
    return {
        "trading_enabled": state_store.is_trading_enabled(),
        "mode": os.environ.get("PYQUANT_MODE", "live").strip().lower(),
        "signal_only_mode": _signal_only_mode(),
    }


@app.post("/api/status")
def set_status(body: TradingSwitch):
    state_store.set_trading_enabled(body.enabled)
    return {
        "trading_enabled": state_store.is_trading_enabled(),
        "mode": os.environ.get("PYQUANT_MODE", "live").strip().lower(),
        "signal_only_mode": _signal_only_mode(),
    }


class SignalSourceSettings(BaseModel):
    """2026-11-03 (shadow signal comparison) — see PLAN.md's 2026-11-03
    entry and pyq_p4.py's SignalGenerator.load_params()/hourly_task()
    for the full design. Both fields are stored as plain pyquant_kv
    flags (`live_signal_source`, `shadow_comparison_enabled`) that the
    orchestra (the only credential holder) reads fresh every tick —
    this API never gains the ability to place a trade itself, exactly
    like the existing trading_enabled off-switch; it only flips a flag
    the orchestra decides how to act on."""
    live_signal_source: Optional[str] = None       # "p4_search" | "walkforward"
    shadow_comparison_enabled: Optional[bool] = None


@app.get("/api/signal-source")
def get_signal_source():
    """Current live-trading parameter source and shadow-comparison
    toggle. `live_signal_source` decides which optimizer's params
    actually size/fire real orders (default 'p4_search', today's
    unchanged production behavior); `shadow_comparison_enabled`
    decides whether the OTHER source also gets computed and recorded
    every hour, read-only, for comparison (default False — off, since
    it roughly doubles the nightly optimizer's runtime; see
    p4_orchestra.py's _run_shadow_param_search() for the timeout risk
    this guards against)."""
    return {
        "live_signal_source": state_store.get_json("live_signal_source", "p4_search"),
        "shadow_comparison_enabled": bool(state_store.get_json("shadow_comparison_enabled", False)),
        "walkforward_params_available": state_store.get_json("walkforward_optimal_params") is not None,
    }


@app.post("/api/signal-source")
def set_signal_source(body: SignalSourceSettings):
    if body.live_signal_source is not None:
        if body.live_signal_source not in ("p4_search", "walkforward"):
            raise HTTPException(status_code=400, detail="live_signal_source must be 'p4_search' or 'walkforward'")
        if body.live_signal_source == "walkforward" and state_store.get_json("walkforward_optimal_params") is None:
            # Not blocked outright — SignalGenerator.load_params() already
            # falls back to 'p4_search' safely if this is empty — but the
            # UI should know the switch won't actually take effect yet.
            state_store.set_json("live_signal_source", body.live_signal_source)
            return {
                "live_signal_source": body.live_signal_source,
                "shadow_comparison_enabled": bool(state_store.get_json("shadow_comparison_enabled", False)),
                "warning": ("No walkforward_optimal_params exist yet (the shadow optimizer hasn't "
                            "completed a run) — live trading will keep using p4_search's params "
                            "until it has. Enable shadow_comparison_enabled and wait for the next "
                            "daily_optimizer() run, or trigger one manually."),
            }
        state_store.set_json("live_signal_source", body.live_signal_source)
    if body.shadow_comparison_enabled is not None:
        state_store.set_json("shadow_comparison_enabled", bool(body.shadow_comparison_enabled))
    return {
        "live_signal_source": state_store.get_json("live_signal_source", "p4_search"),
        "shadow_comparison_enabled": bool(state_store.get_json("shadow_comparison_enabled", False)),
    }


class UkfBypassSettings(BaseModel):
    """2026-12-01 (owner request: "add bypass_persisted_ukf_for_signal
    to the Settings UI for easy toggle just in case") — same
    read-a-flag/write-a-flag pattern as trading_enabled and
    SignalSourceSettings above: this API never flips the UKF path
    itself, it only sets the kv flag pyq_p4.py's hourly_task() already
    reads fresh every tick (state_store.get_json(_BYPASS_PERSISTED_UKF_KEY,
    False) — default changed to False on 2026-12-01, see PLAN.md, after
    the from-scratch-every-tick path was found to be why live signal
    generation had gone silent for 5 days). True = bypass ON (fresh
    from-scratch UKF retrain every tick, momentum-less, the setting
    that caused the drought); False = bypass OFF (persisted/restored
    UKF state, momentum-carrying, matches walkforward.py and the
    optimizer's own assumptions — now the default)."""
    bypass_persisted_ukf_for_signal: Optional[bool] = None


@app.get("/api/ukf-bypass")
def get_ukf_bypass():
    return {
        "bypass_persisted_ukf_for_signal": bool(state_store.get_json("bypass_persisted_ukf_for_signal", False)),
    }


@app.post("/api/ukf-bypass")
def set_ukf_bypass(body: UkfBypassSettings):
    if body.bypass_persisted_ukf_for_signal is not None:
        state_store.set_json("bypass_persisted_ukf_for_signal", bool(body.bypass_persisted_ukf_for_signal))
    return {
        "bypass_persisted_ukf_for_signal": bool(state_store.get_json("bypass_persisted_ukf_for_signal", False)),
    }


class SlCapSettings(BaseModel):
    """2026-12-05 (owner request, reverting 2026-12-03's forced SL cap):
    "undo the fix, instead set it as input field in the settings to set
    the amounts manually." Same read-a-value/write-a-value pattern as
    UkfBypassSettings above: this API never clamps an SL price itself —
    it only sets the kv key `sl_max_leveraged_pct` that p4_utils.py's
    _calculate_sl_price() reads fresh on every call and threads into
    pyquant_signal_math.sl_delta()'s now-opt-in `max_leveraged_pct` cap.
    None/omitted for a symbol means "no cap for that symbol" — the
    default, matching pre-2026-12-03 behavior. Values are leveraged-loss
    fractions (0.175 == 17.5%), same convention as the Drawdown column
    on the Signals page and the original SL_MAX_LEVERAGED_PCT constant."""
    btc_max_leveraged_pct: Optional[float] = None
    eth_max_leveraged_pct: Optional[float] = None
    btc_enabled: Optional[bool] = None
    eth_enabled: Optional[bool] = None


def _sl_cap_response():
    cap = state_store.get_json("sl_max_leveraged_pct", None) or {}
    return {
        "btc_max_leveraged_pct": cap.get("BTC"),
        "eth_max_leveraged_pct": cap.get("ETH"),
        "enabled": bool(cap),
    }


@app.get("/api/sl-cap")
def get_sl_cap():
    return _sl_cap_response()


@app.post("/api/sl-cap")
def set_sl_cap(body: SlCapSettings):
    cap = state_store.get_json("sl_max_leveraged_pct", None) or {}
    if body.btc_enabled is False:
        cap.pop("BTC", None)
    elif body.btc_max_leveraged_pct is not None:
        cap["BTC"] = float(body.btc_max_leveraged_pct)
    if body.eth_enabled is False:
        cap.pop("ETH", None)
    elif body.eth_max_leveraged_pct is not None:
        cap["ETH"] = float(body.eth_max_leveraged_pct)
    state_store.set_json("sl_max_leveraged_pct", cap)
    return _sl_cap_response()


class OptimizerTriggerRequest(BaseModel):
    """2026-11-04 — POST /api/optimizer/trigger body. `which` picks
    which optimizer(s) to run on the NEXT cron tick (~5 min, GitHub
    Actions' */5 * * * * schedule — this API never runs the optimizer
    itself; it only sets a flag the orchestra reads, same pattern as
    trading_enabled). Requesting 'both' queues both, but
    p4_orchestra.py's _run_pending_manual_optimizer() runs at most ONE
    of them per tick — the other follows on the tick after, never
    back-to-back in the same process (see that function's docstring
    for the 10-minute-timeout reasoning)."""
    which: str  # "p4_search" | "walkforward" | "both"


@app.get("/api/optimizer/trigger")
def get_optimizer_trigger():
    """Current pending manual-trigger flags plus each optimizer's most
    recent run (any trigger), so the Settings page can show "last ran
    at X" / "queued, runs within ~5 min" without a second round trip."""
    pending = state_store.get_json("manual_optimizer_request") or {}
    p4_runs = state_store.list_runs(run_type="daily_optimizer", limit=1)
    wf_runs = state_store.list_runs(run_type="shadow_optimizer", limit=1)
    return {
        "pending": {
            "p4_search": bool(pending.get("p4_search")),
            "walkforward": bool(pending.get("walkforward")),
        },
        "last_run": {
            "p4_search": p4_runs[0] if p4_runs else None,
            "walkforward": wf_runs[0] if wf_runs else None,
        },
    }


@app.post("/api/optimizer/trigger")
def post_optimizer_trigger(body: OptimizerTriggerRequest):
    if body.which not in ("p4_search", "walkforward", "both"):
        raise HTTPException(status_code=400, detail="which must be 'p4_search', 'walkforward', or 'both'")
    pending = state_store.get_json("manual_optimizer_request") or {}
    if body.which in ("p4_search", "both"):
        pending["p4_search"] = True
    if body.which in ("walkforward", "both"):
        pending["walkforward"] = True
    state_store.set_json("manual_optimizer_request", pending)
    return {
        "queued": body.which,
        "pending": {
            "p4_search": bool(pending.get("p4_search")),
            "walkforward": bool(pending.get("walkforward")),
        },
        "note": ("Runs on the next GitHub Actions cron tick (~5 min). If 'both' was "
                 "requested, they run on two separate ticks, never together — see "
                 "p4_orchestra.py's _run_pending_manual_optimizer()."),
    }


@app.get("/api/anchor/trigger")
def get_anchor_trigger():
    """2026-11-12 (manual "Anchor Now" trigger, Settings page) — current
    pending flag plus the most recent UKF retrain heartbeat (whichever
    kind, automatic or manual — see pyquant_ukf_retrain_heartbeat's
    `triggered_by` field), so the Settings page can show "last anchored
    at X" / "queued, runs within ~5 min" without a second round trip.
    Same read-only, no-credentials pattern as every other endpoint here."""
    return {
        "pending": bool(state_store.get_json("manual_anchor_request", False)),
        "last_heartbeat": state_store.get_json("pyquant_ukf_retrain_heartbeat"),
    }


@app.post("/api/anchor/trigger")
def post_anchor_trigger():
    """Sets the `manual_anchor_request` kv flag — same trust-boundary
    pattern as every other write this API makes (trading_enabled,
    manual_optimizer_request, live_signal_source, …): this never runs
    the retrain itself, only flags it for the next GitHub Actions cron
    tick (~5 min) to pick up via p4_orchestra.py's
    _run_pending_manual_anchor(). Re-anchoring is cheap (two Alpaca bar
    fetches + a UKF fit per symbol) so, unlike the optimizer triggers,
    there's nothing to stagger or queue — it just runs on the very next
    tick alongside everything else."""
    state_store.set_json("manual_anchor_request", True)
    return {
        "queued": True,
        "note": "Runs on the next GitHub Actions cron tick (~5 min).",
    }


@app.get("/api/signal/trigger")
def get_signal_trigger():
    """2026-11-13 (manual "Generate Signal Now" trigger, Settings page) —
    added so the just-shipped persisted-state UKF bypass
    (pyq_p4._fresh_signal_ukf_predict()) can be confirmed within the
    next ~5-minute cron tick instead of waiting up to an hour for the
    next real hourly tick. Mirrors GET /api/anchor/trigger exactly:
    current pending flag plus the last cron tick's own heartbeat (the
    best available "did a tick actually run yet" signal — hourly_task()
    itself has no dedicated heartbeat key, but every cron tick, manual
    or not, updates pyq_p4_cron_heartbeat), so the Settings page can
    show "queued, runs within ~5 min" without a second round trip."""
    return {
        "pending": bool(state_store.get_json("manual_signal_request", False)),
        "last_cron_tick": state_store.get_json("pyq_p4_cron_heartbeat"),
    }


@app.post("/api/signal/trigger")
def post_signal_trigger():
    """Sets the `manual_signal_request` kv flag — same trust-boundary
    pattern as every other write this API makes (trading_enabled,
    manual_anchor_request, manual_optimizer_request, …): this never runs
    signal generation itself, only flags it for the next GitHub Actions
    cron tick (~5 min) to pick up via pyq_p4._run_pending_manual_signal().
    SIGNAL_ONLY_MODE (live on origin/main) means this can never place a
    real exchange order no matter how many extra times it runs this
    hour — it only generates/logs a signal and its diagnostics, which
    is exactly what's needed to confirm the UKF bypass without waiting."""
    state_store.set_json("manual_signal_request", True)
    return {
        "queued": True,
        "note": "Runs on the next GitHub Actions cron tick (~5 min).",
    }


@app.get("/api/config")
def get_config():
    """
    Masked configuration presence check for the "API Keys & Settings"
    screen — booleans only, never the actual secret values (this endpoint
    reads THIS process's own env vars, i.e. whatever is set in the Vercel
    project's Environment Variables, not the orchestra VPS's .env file).
    """
    keys = [
        "ALPACA_API_KEY", "ALPACA_SECRET_KEY",
        "BYBIT_API_KEY", "BYBIT_SECRET_KEY",
        "BINANCE_API_KEY", "BINANCE_SECRET_KEY",
        "BINANCE_TESTNET_API_KEY", "BINANCE_TESTNET_SECRET_KEY",
        "TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID",
        "DATABASE_URL",
    ]
    return {k: bool(os.environ.get(k, "").strip()) for k in keys}


# ── Signals (Signals + Live Monitor screens) ────────────────────────────

@app.get("/api/signals")
def get_signals(
    symbol: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    limit: int = Query(200, ge=1, le=1000),
):
    return {"signals": state_store.list_signals(symbol=symbol, status=status, limit=limit)}


@app.get("/api/signals/open")
def get_open_signals():
    """Shorthand for the Live Monitor screen's "currently open" table."""
    return {"signals": state_store.list_signals(status="open", limit=50)}


@app.get("/api/signals/{signal_id}/detail")
def get_signal_detail(signal_id: int):
    """2026-11-13 (Signals page row click-through) — "every data
    regarding that tick as is currently being collected": the signal
    row itself, plus the nearest live diagnostic row for that symbol/
    hour (ukf_velocity, raw_close, fresh_pred, signal_source_pred,
    train window, gate state — whatever's on pyquant_diagnostics_history
    for that tick) and, when a completed backtest run exists, that
    run's own diagnostic row at the same hour for reference. Reuses
    _nearest_gate_states() (same same-UTC-hour match Compare already
    uses) rather than duplicating that lookup — this is the same data,
    just reached by clicking a signal instead of picking a timestamp by
    hand. Declared after the static /api/signals/open and
    /api/signals/baseline routes above so this path-param route can
    never shadow them."""
    signal = state_store.get_signal(signal_id)
    if signal is None:
        raise HTTPException(status_code=404, detail=f"Signal {signal_id} not found")
    run_id = None
    try:
        wf_runs = state_store.list_runs(run_type="walkforward", limit=1)
        if wf_runs and wf_runs[0].get("status") == "completed":
            run_id = wf_runs[0]["id"]
    except Exception:
        pass
    live_diagnostics, _, backtest_diagnostics = _nearest_gate_states(
        signal["symbol"], signal.get("opened_at") or datetime.now(timezone.utc).isoformat(), run_id,
    )
    return {
        "signal": signal,
        "live_diagnostics": live_diagnostics,
        "backtest_diagnostics": backtest_diagnostics,
        "backtest_run_id": run_id,
    }


# ── Signals baseline ("fresh start") — 2026-10-26 ────────────────────────
#
# A soft, non-destructive marker: GET /api/dashboard (and GET /api/compare
# below) exclude anything opened before this timestamp from their
# figures, but nothing is deleted — the Signals page (GET /api/signals)
# always shows full history regardless. Added after the TP/SL
# close-tracking fix (PLAN.md 2026-10-25) closed a backlog of old
# signals whose PnL numbers predate that fix, and the owner asked for
# the system to "start fresh" going forward without losing that history.

@app.get("/api/signals/baseline")
def get_signals_baseline():
    return {"reset_at": state_store.get_signals_baseline()}


@app.post("/api/signals/baseline/reset")
def reset_signals_baseline():
    ts = state_store.set_signals_baseline()
    return {"reset_at": ts}


@app.post("/api/signals/baseline/clear")
def clear_signals_baseline():
    state_store.clear_signals_baseline()
    return {"reset_at": None}


# ── Heartbeat / engine-liveness diagnostics (Live Monitor screen) ───────
#
# Signal-visibility audit (2026-10-19/20): before this endpoint existed,
# the only proof the UI had that the engine was connected at all was
# /api/config's boolean "is this env var set" check — on an hours-long
# stretch with zero fired signals (expected strategy behavior; see
# PLAN.md/DOCS.md), that's indistinguishable from the cron job not running
# at all. This endpoint surfaces two things cron_runner.py/pyq_p4.py now
# persist on every tick regardless of outcome: (a) a plain "a tick
# happened at time T" heartbeat, and (b) per-symbol signal-generation
# diagnostics — trend, pct_diff/vol vs. their thresholds, and the
# entry-direction "strict" gate with how close price came to clearing it.
# Neither of these changes which signals fire; they only make the existing
# decision visible.
@app.get("/api/heartbeat")
def get_heartbeat():
    cron = state_store.get_json("pyq_p4_cron_heartbeat")
    diagnostics = state_store.get_json("pyq_p4_signal_diagnostics")
    now = datetime.now(timezone.utc)
    age_seconds = None
    if cron and cron.get("ts"):
        try:
            last_ts = datetime.fromisoformat(cron["ts"])
            age_seconds = (now - last_ts).total_seconds()
        except Exception:
            age_seconds = None

    # 2026-10-27: surfaces p4_orchestra.py's daily UKF re-anchor result
    # (pyquant_ukf_retrain_heartbeat, written by _run_daily_ukf_retrain())
    # so "is the UKF actually being retrained" is answerable from the UI
    # instead of a GitHub Actions log dig — see PLAN.md's same-dated entry
    # for the "no new signal for 3 days" root cause this was added for
    # (a slow param-search timing out the job before the re-anchor ran).
    ukf_retrain = state_store.get_json("pyquant_ukf_retrain_heartbeat")
    ukf_retrain_age_seconds = None
    if ukf_retrain and ukf_retrain.get("ts"):
        try:
            ukf_retrain_age_seconds = (now - datetime.fromisoformat(ukf_retrain["ts"])).total_seconds()
        except Exception:
            ukf_retrain_age_seconds = None

    return {
        "cron": cron,
        "cron_age_seconds": age_seconds,
        "signal_diagnostics": diagnostics or {},
        "ukf_retrain": ukf_retrain,
        "ukf_retrain_age_seconds": ukf_retrain_age_seconds,
    }


# 2026-10-31: history counterpart to the "last tick only" diagnostics
# blob above — see pyquant_state.py's pyquant_diagnostics_history table
# comment and record_diagnostic_history()/list_diagnostic_history()
# docstrings. Powers the Live Monitor page's new history chart/table.
@app.get("/api/diagnostics/history")
def get_diagnostics_history(
    symbol: Optional[str] = Query(None),
    limit: int = Query(300, ge=1, le=2000),
    source: Optional[str] = Query(
        None, description="'p4_search' or 'walkforward' — see record_diagnostic_history(). "
                           "Omit to get both sources interleaved (fine for an all-sources table; "
                           "pass this when charting ONE source's trend, so a shadow row never "
                           "shows up mixed into a chart of the other optimizer's readings)."
    ),
):
    return {"history": state_store.list_diagnostic_history(symbol=symbol, limit=limit, source=source)}


# ── Runs (Backtest screen) ───────────────────────────────────────────────

@app.get("/api/runs")
def get_runs(
    run_type: Optional[str] = Query(None, description='"walkforward" or "daily_optimizer"'),
    limit: int = Query(50, ge=1, le=200),
    include_failed: bool = Query(
        False,
        description="2026-10-25: failed backtest/optimizer runs are hidden from the "
                     "Backtest screen by default (the user's explicit request after a "
                     "Kaggle-push failure left a 'failed' row sitting in the runs list "
                     "next to real results) — pass true to see them, e.g. for debugging.",
    ),
):
    # Over-fetch before filtering so a page of `limit` real runs isn't
    # silently shrunk by however many failed ones happened to be mixed
    # in among the most recent rows.
    runs = state_store.list_runs(run_type=run_type, limit=limit if include_failed else limit * 2)
    if not include_failed:
        runs = [r for r in runs if r.get("status") != "failed"][:limit]
    return {"runs": runs}


@app.get("/api/runs/{run_id}")
def get_run(run_id: int):
    run = state_store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@app.get("/api/runs/{run_id}/trades")
def get_run_trades(run_id: int):
    """2026-10-28: per-trade data for one backtest run — see
    pyquant_state.record_backtest_trades()'s docstring. Not yet
    rendered anywhere in the UI; this is the foundation a future
    Backtest-vs-Live per-trade comparison reads from (PLAN.md's
    2026-10-27 Decisions entry). Returns an empty list (not a 404) for
    a run with no persisted trades — covers both "run predates this
    feature" and "run_type isn't a backtest" without the caller having
    to special-case either."""
    return {"run_id": run_id, "trades": state_store.get_backtest_trades(run_id)}


@app.get("/api/runs/{run_id}/curve")
def get_run_curve(run_id: int):
    """2026-11-02: the real per-bar capital_curve for one backtest run —
    see pyquant_state.record_capital_curve()'s docstring. Returns an
    empty list (not a 404) for a run with no persisted curve (predates
    this feature, or the write failed non-fatally), same convention as
    GET /api/runs/{run_id}/trades above."""
    return {"run_id": run_id, "curve": state_store.get_capital_curve(run_id)}


@app.get("/api/runs/{run_id}/diagnostics")
def get_run_diagnostics(run_id: int, symbol: Optional[str] = Query(None, description='"BTC" or "ETH"')):
    """2026-11-03: per-bar gate diagnostics (vol/strict gate state) for
    one backtest run — see pyquant_state.record_backtest_diagnostics()'s
    docstring. Returns an empty list (not a 404) for a run with none
    persisted, same convention as the trades/curve endpoints above."""
    return {"run_id": run_id, "diagnostics": state_store.get_backtest_diagnostics(run_id, symbol=symbol)}


# ── Backtests (Backtest screen's "Run" button) ──────────────────────────
#
# See KAGGLE.md for full setup/rationale. Short version: Vercel has
# neither the compute time nor a durable filesystem for walkforward.py's
# UKF-training + 150-trial Optuna search, so this endpoint doesn't run it
# itself — it writes an immediate "queued" pyquant_runs row (so the UI has
# something to show right away) and triggers the run elsewhere, which
# updates that same row to "running" then "completed"/"failed" as it
# progresses — the UI just keeps polling GET /api/runs/{id}, exactly like
# any other run.
#
# 2026-10-25: switched the trigger from a Kaggle kernel push
# (_push_kaggle_kernel(), kept below, as a documented backup — see
# KAGGLE.md's "GitHub Actions alternative" section for why) to a GitHub
# Actions workflow_dispatch (_trigger_github_backtest()). Root cause of
# the switch: even after fixing the kernel-type 409 Conflict, a
# subsequent real backtest attempt failed again with Kaggle's own UI
# showing no error log at all — nothing programmatic to inspect from
# this session, and nothing for the owner to act on either. GitHub
# Actions' log viewer has already proven reliable for this exact
# dependency stack (orchestra.yml's cron tick installs the same
# requirements.txt successfully every ~5 minutes), so moving backtest
# EXECUTION there kept everything that was already working and only
# replaced the part that wasn't.
#
# 2026-10-29: this is now the PRIMARY path (confirmed working live —
# the sys.path ModuleNotFoundError that blocked it is fixed), and its
# historical-data source changed too: .github/workflows/backtest.yml's
# own job now calls data_download.py directly against Alpaca (same
# call daily_optimizer() already makes for the live engine) instead of
# downloading a Kaggle Dataset snapshot that only updates when someone
# manually re-uploads it — running the UI's "check current behavior"
# button against stale, hand-maintained data defeated the point. No
# dataset_slug is needed here anymore; KAGGLE_DATASET_SLUG is still
# read by sync_backtest_to_kaggle() below, since the Kaggle-kernel
# BACKUP path runs inside Kaggle's own sandbox with no Alpaca
# credentials attached to it, so it still needs a pre-staged dataset.

@app.post("/api/backtests")
def create_backtest(body: BacktestRequest):
    github_token = os.environ.get("GITHUB_DISPATCH_TOKEN", "").strip()
    if not github_token:
        raise HTTPException(
            status_code=503,
            detail=(
                "Backtest triggering isn't configured on this deployment "
                "(missing GITHUB_DISPATCH_TOKEN env var) — see "
                "KAGGLE.md's \"GitHub Actions alternative\" section."
            ),
        )

    params = body.model_dump(exclude_none=True)
    run_id = state_store.request_backtest(run_type="walkforward", params=params, symbol="BTC+ETH")
    if run_id is None:
        raise HTTPException(status_code=500, detail="Could not create the queued run (state store write failed)")

    try:
        _trigger_github_backtest(run_id, params, github_token)
    except Exception as e:
        # The queued row stays "queued" forever if we don't mark it —
        # fail it immediately so the UI shows a real error instead of a
        # run that silently never progresses.
        state_store.update_run_status(run_id, "failed", error=f"GitHub Actions dispatch failed: {e}")
        raise HTTPException(status_code=502, detail=f"Could not start the backtest workflow: {e}")

    return {"run_id": run_id, "status": "queued"}


@app.post("/api/backtests/sync-to-kaggle")
def sync_backtest_to_kaggle(body: BacktestRequest):
    """The manual-trigger half of the Kaggle path (KAGGLE.md Part K): pushes
    a new version of the same Kaggle kernel with this run's values baked
    into run_backtest.py's RUN PARAMETERS block, then returns the kernel's
    URL so the owner can open it in Kaggle's own editor and click "Save &
    Run All" themselves — full, visible console output, no GitHub Actions
    involved. Separate from POST /api/backtests (the GitHub-Actions path,
    now the default "Run Backtest" button) — this is the "Sync to Kaggle"
    button instead, for when a hands-on re-run with full visibility is
    wanted, or GitHub Actions' own path is blocked for some reason."""
    username = os.environ.get("KAGGLE_USERNAME", "").strip()
    key = os.environ.get("KAGGLE_KEY", "").strip()
    dataset_slug = os.environ.get("KAGGLE_DATASET_SLUG", "").strip()
    for _prefix in ("https://www.kaggle.com/datasets/", "http://www.kaggle.com/datasets/",
                     "www.kaggle.com/datasets/", "kaggle.com/datasets/"):
        if dataset_slug.lower().startswith(_prefix):
            dataset_slug = dataset_slug[len(_prefix):]
            break
    dataset_slug = dataset_slug.strip("/")

    if not (username and key and dataset_slug):
        raise HTTPException(
            status_code=503,
            detail=(
                "Kaggle sync isn't configured on this deployment (missing "
                "KAGGLE_USERNAME/KAGGLE_KEY/KAGGLE_DATASET_SLUG env vars) "
                "— see KAGGLE.md Part D/E."
            ),
        )

    params = body.model_dump(exclude_none=True)
    run_id = state_store.request_backtest(run_type="walkforward", params=params, symbol="BTC+ETH")
    if run_id is None:
        raise HTTPException(status_code=500, detail="Could not create the queued run (state store write failed)")

    try:
        _push_kaggle_kernel(run_id, params, username, key, dataset_slug)
    except Exception as e:
        state_store.update_run_status(run_id, "failed", error=f"Kaggle kernel push failed: {e}")
        raise HTTPException(status_code=502, detail=f"Could not push to Kaggle: {e}")

    # Stays "queued" — unlike the GitHub Actions path, nothing here starts
    # the run itself. A human (or Kaggle's own auto-run-on-push setting,
    # if the owner has turned that on) is what actually runs it next.
    kernel_slug = f"{username}/pyquant-backtest-runner"
    return {
        "run_id": run_id,
        "status": "queued",
        "kaggle_kernel_url": f"https://www.kaggle.com/code/{kernel_slug}",
        "note": "Pushed. Open the kernel in Kaggle's editor and click \"Save & Run All\" to start it.",
    }


def _trigger_github_backtest(run_id: int, params: dict, github_token: str) -> None:
    """Fires .github/workflows/backtest.yml's workflow_dispatch trigger via
    GitHub's REST API — see this section's header comment above for why
    this replaced a direct Kaggle kernel push. `github_token` is a
    fine-grained PAT scoped to this repo with Actions: read/write (the
    SAME kind of token GITHUB_ACTIONS_SETUP.md Part G already has the
    owner create for the cron-reliability pinger — reuse that one, or
    make a second one the same way).

    No dataset_slug input anymore (2026-10-29) — the workflow pulls
    fresh data straight from Alpaca now (see backtest.yml's own header
    comment), not a Kaggle Dataset.

    Raises on any non-204 response — the caller above turns that into a
    failed run + a 502, rather than leaving the run stuck on "queued"."""
    import requests

    workflow_dispatch_inputs = {
        "run_id": str(run_id),
    }
    if params.get("walk_forward_days") is not None:
        workflow_dispatch_inputs["walk_forward_days"] = str(params["walk_forward_days"])
    if params.get("start_date"):
        workflow_dispatch_inputs["start_date"] = str(params["start_date"])
    if params.get("end_date"):
        workflow_dispatch_inputs["end_date"] = str(params["end_date"])
    if params.get("bayesian_trials") is not None:
        workflow_dispatch_inputs["bayesian_trials"] = str(params["bayesian_trials"])
    if params.get("leverage") is not None:
        workflow_dispatch_inputs["leverage"] = str(params["leverage"])
    if params.get("use_bayesian") is not None:
        workflow_dispatch_inputs["use_bayesian"] = bool(params["use_bayesian"])
    if params.get("use_atr_sl") is not None:
        workflow_dispatch_inputs["use_atr_sl"] = bool(params["use_atr_sl"])

    resp = requests.post(
        "https://api.github.com/repos/Pyrex611/pyq-p3/actions/workflows/backtest.yml/dispatches",
        headers={
            "Authorization": f"Bearer {github_token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
        },
        json={"ref": "main", "inputs": workflow_dispatch_inputs},
        timeout=15,
    )
    if resp.status_code != 204:
        raise RuntimeError(f"GitHub API returned {resp.status_code}: {resp.text[:500]}")


# 2026-10-26: this is the "manual-trigger" path's push half — the owner's
# ask was "paste it in Kaggle manually... OR have it automatically put the
# code there like it does currently" (PLAN.md/KAGGLE.md Part K). It stopped
# being create_backtest()'s own trigger on 2026-10-25 (GitHub Actions is the
# default execution path now — see that function's header comment above),
# but it's very much alive again as what POST /api/backtests/sync-to-kaggle
# (below) calls: push fresh values into the SAME kernel slug, then the
# owner opens Kaggle's own editor and clicks "Save & Run All" for full,
# visible console output — or lets Kaggle's own auto-run-on-push behavior
# start it. Rewritten 2026-10-26 to match kaggle_backtest/run_backtest.py's
# new design: that script no longer reads a separate params.json (which
# was invisible unless you went looking for it, and not hand-editable
# before a manual re-run) — it reads inline module-level constants instead,
# between the `# ── RUN PARAMETERS ──` / `# ── END RUN PARAMETERS ──`
# marker comments. This function now does the equivalent of hand-editing
# those lines: read the template, string-replace that exact block with one
# baking in this run's real values, then push the result. If those marker
# strings are ever renamed in run_backtest.py, update _RUN_PARAMS_START/
# _RUN_PARAMS_END below in the same change — they must match verbatim.
def _push_kaggle_kernel(run_id: int, params: dict, username: str, key: str, dataset_slug: str) -> None:
    """Copies the kaggle_backtest/ template into a temp dir with this run's
    parameters baked directly into its RUN PARAMETERS block (see header
    comment above), points kernel-metadata.json at the configured dataset,
    and pushes a NEW VERSION of the SAME kernel slug every time (not a new
    slug per run) — deliberately, so the DATABASE_URL Kaggle Secret
    attached once, by hand, in the Kaggle web editor (see KAGGLE.md Part D)
    stays attached across every push. Kaggle attaches a secret to a
    kernel, not to one specific version of it, so pushing new code to the
    same existing kernel id keeps that attachment — pushing under a fresh
    slug per run would NOT (a brand-new kernel has no secrets attached
    until someone opens it in the editor and toggles one on, which defeats
    the point of triggering runs with no human in the loop). The practical
    corollary: only one backtest can usefully be in flight at a time — a
    second push while one is still running starts a new version of the
    same kernel, and KAGGLE.md documents this as a known, accepted
    limitation rather than something this code tries to queue or
    serialize itself.

    Raises on any failure — the caller below turns that into a failed run
    + a 502, rather than leaving the run stuck."""
    import json
    import re
    import shutil
    import tempfile

    os.environ.setdefault("KAGGLE_USERNAME", username)
    os.environ.setdefault("KAGGLE_KEY", key)

    # Found 2026-10-20 via a live 502's error detail (surfaced only after
    # that turn's apiGet/apiPost fix — see PLAN.md): "[Errno 30] Read-only
    # file system: '/home/sbx_user1051'". That path is $HOME inside
    # Vercel's Python sandbox, and it's read-only — only /tmp is writable.
    # Even with KAGGLE_USERNAME/KAGGLE_KEY set as env vars, the kaggle
    # package's KaggleApi still resolves (and on some code paths tries to
    # create) a config directory that defaults to `~/.kaggle`, i.e.
    # os.path.expanduser("~")/.kaggle — which is that read-only $HOME.
    # Fix: point KAGGLE_CONFIG_DIR at a directory under /tmp (the one
    # writable path in this sandbox) and pre-create it with a kaggle.json
    # written from the same credentials, so every code path the library
    # might take — env-var lookup or config-file lookup — resolves
    # successfully regardless of which one this installed version
    # actually uses internally.
    _kaggle_config_dir = "/tmp/.kaggle"
    os.makedirs(_kaggle_config_dir, exist_ok=True)
    os.environ["KAGGLE_CONFIG_DIR"] = _kaggle_config_dir
    _kaggle_json_path = os.path.join(_kaggle_config_dir, "kaggle.json")
    with open(_kaggle_json_path, "w") as f:
        json.dump({"username": username, "key": key}, f)
    os.chmod(_kaggle_json_path, 0o600)  # the kaggle CLI/library warns (non-fatally) if this is left world-readable

    from kaggle.api.kaggle_api_extended import KaggleApi  # local import: optional dep, see KAGGLE.md

    template_dir = _REPO_ROOT / "kaggle_backtest"
    with tempfile.TemporaryDirectory() as tmp:
        with open(template_dir / "run_backtest.py") as f:
            script = f.read()
        script = _render_run_params_block(script, run_id, params, dataset_slug)
        with open(os.path.join(tmp, "run_backtest.py"), "w") as f:
            f.write(script)

        with open(template_dir / "kernel-metadata.json") as f:
            meta = json.load(f)
        meta["id"] = f"{username}/pyquant-backtest-runner"
        meta["dataset_sources"] = [dataset_slug]
        with open(os.path.join(tmp, "kernel-metadata.json"), "w") as f:
            json.dump(meta, f)

        api = KaggleApi()
        api.authenticate()
        api.kernels_push(tmp)


_RUN_PARAMS_START = "# ── RUN PARAMETERS "
_RUN_PARAMS_END = "# ── END RUN PARAMETERS "


def _render_run_params_block(script: str, run_id: int, params: dict, dataset_slug: str) -> str:
    """String-replaces run_backtest.py's RUN PARAMETERS block (the lines
    between the `# ── RUN PARAMETERS ──` / `# ── END RUN PARAMETERS ──`
    marker comments) with one baking in this run's real values — the
    automated-push equivalent of hand-editing those same constants in
    Kaggle's own editor. Raises ValueError if the markers aren't found
    (fail loudly rather than silently pushing the template's placeholder
    defaults — exactly the bug this rewrite exists to prevent)."""
    import re

    start_idx = script.find(_RUN_PARAMS_START)
    end_idx = script.find(_RUN_PARAMS_END)
    if start_idx == -1 or end_idx == -1 or end_idx < start_idx:
        raise ValueError(
            "run_backtest.py's RUN PARAMETERS markers were not found — "
            "template may have been edited; _render_run_params_block() "
            "needs updating to match (see api/index.py's comment above "
            "_push_kaggle_kernel())."
        )
    # end_idx currently points at the start of the END marker's own line;
    # walk it back to the end of the PREVIOUS line so that line (the last
    # real parameter assignment) is kept, and walk start_idx forward past
    # its own marker line so that one is replaced along with the body.
    block_start = script.find("\n", start_idx) + 1
    block_end = end_idx

    def _lit(key: str):
        v = params.get(key)
        if v is None:
            return "None"
        if isinstance(v, bool):
            return "True" if v else "False"
        if isinstance(v, (int, float)):
            return repr(v)
        return repr(str(v))

    new_block = (
        f"RUN_ID = {run_id!r}\n"
        f"WALK_FORWARD_DAYS = {_lit('walk_forward_days')}\n"
        f"BAYESIAN_TRIALS = {_lit('bayesian_trials')}\n"
        f"LEVERAGE = {_lit('leverage')}\n"
        f"USE_BAYESIAN = {_lit('use_bayesian')}\n"
        f"USE_ATR_SL = {_lit('use_atr_sl')}\n"
        f"DATASET_SLUG = {dataset_slug!r}\n"
    )
    return script[:block_start] + new_block + script[block_end:]


@app.get("/api/backtests/bounds")
def get_backtest_bounds():
    """Returns historical data boundaries to constrain Backtest UI date pickers."""
    today = datetime.now(timezone.utc).date()
    earliest = today - timedelta(days=366)
    return {
        "max_days": 366,
        "earliest_date": earliest.isoformat(),
        "latest_date": today.isoformat(),
        "default_days": 15,
    }


# ── Dashboard summary ────────────────────────────────────────────────────

@app.get("/api/dashboard")
def get_dashboard():
    """One combined payload for the Main/Dashboard screen so the frontend
    doesn't have to make four round trips on first paint."""
    # 2026-10-26 ("fresh start"): if a signals baseline has been set
    # (POST /api/signals/reset-baseline), everything opened before it is
    # excluded from every figure below — it still exists (Signals page,
    # GET /api/compare), this is a display filter, not a delete. See
    # pyquant_state.py's get_signals_baseline() docstring for why.
    baseline = state_store.get_signals_baseline()

    def _after_baseline(s: dict) -> bool:
        if not baseline or not s.get("opened_at"):
            return True
        try:
            return datetime.fromisoformat(s["opened_at"]) >= datetime.fromisoformat(baseline)
        except Exception:
            return True

    open_signals = [s for s in state_store.list_signals(status="open", limit=50) if _after_baseline(s)]
    # 2026-12-05: "closed_" prefix match, not "anything but open" — a
    # 'pending_fill' (Limit order not yet confirmed filled) or
    # 'expired_unfilled' row never actually traded. See
    # pyquant_state.log_signal()'s order_type docstring.
    recent_closed = [
        s for s in state_store.list_signals(limit=50)
        if (s["status"] or "").startswith("closed_") and _after_baseline(s)
    ][:10]
    runs = state_store.list_runs(limit=1)
    # 2026-10-25 (PnL-by-percentage): a summed dollar PnL is meaningless
    # under SIGNAL_ONLY_MODE (no real wallet balance — see PLAN.md's
    # 2026-10-25 entry on the TP/SL close-tracking bug this is paired
    # with), so the headline figure is now the AVERAGE leveraged
    # percentage return across recently-closed signals that have one
    # (realized_pnl_pct; older rows closed before this field existed
    # don't, and are excluded from the average rather than counted as
    # 0%). realized_pnl (USD) is kept as a secondary figure for paper/live
    # rows where a real balance delta is meaningful.
    perf = state_store.compute_live_performance(since=baseline, limit=200)
    closed_recent_all = [
        s for s in state_store.list_signals(limit=200)
        if (s["status"] or "").startswith("closed_") and _after_baseline(s)
    ]
    realized_pnl_30 = sum((s.get("realized_pnl") or 0.0) for s in closed_recent_all)
    # Signal-visibility audit (2026-10-19/20): include a thin heartbeat
    # summary here too (full detail is GET /api/heartbeat) so the main
    # Dashboard screen itself shows engine-liveness on first paint, not
    # just the Live Monitor screen.
    cron = state_store.get_json("pyq_p4_cron_heartbeat")
    cron_age_seconds = None
    if cron and cron.get("ts"):
        try:
            cron_age_seconds = (datetime.now(timezone.utc) - datetime.fromisoformat(cron["ts"])).total_seconds()
        except Exception:
            cron_age_seconds = None
    return {
        "trading_enabled": state_store.is_trading_enabled(),
        "mode": os.environ.get("PYQUANT_MODE", "live").strip().lower(),
        "open_positions": open_signals,
        "recent_closed": recent_closed,
        "last_run": runs[0] if runs else None,
        "realized_pnl_recent": realized_pnl_30,
        "avg_pnl_pct_recent": perf["avg_pnl_pct"],
        "win_rate_pct_recent": perf["win_rate_pct"],
        "signals_baseline_at": baseline,
        "cron_last_tick_at": cron.get("ts") if cron else None,
        "cron_age_seconds": cron_age_seconds,
    }


_RETURNS_WINDOWS = {
    "24h": timedelta(hours=24), "2d": timedelta(days=2), "7d": timedelta(days=7),
    "2w": timedelta(weeks=2), "1m": timedelta(days=30), "all": None,
}


@app.get("/api/dashboard/returns")
def get_dashboard_returns(window: str = Query("24h", description="One of 24h, 2d, 7d, 2w, 1m, all")):
    """2026-11-13 (Dashboard "Returns (%)" card, owner UI request) — avg.
    leveraged-%% return + trade/win count over a selectable trailing
    window, reusing compute_live_performance()'s existing `since` filter
    (the same aggregation GET /api/dashboard's "Avg. Return (recent)"
    tile already uses, just over the last 10 closed signals / a fixed
    window instead of a chosen one) rather than a second, separately-
    maintained computation. `window="all"` passes since=None (every
    closed signal, respecting the signals baseline below either way)."""
    if window not in _RETURNS_WINDOWS:
        raise HTTPException(status_code=400, detail=f"window must be one of {list(_RETURNS_WINDOWS)}")
    baseline = state_store.get_signals_baseline()
    delta = _RETURNS_WINDOWS[window]
    since = None
    if delta is not None:
        cutoff = (datetime.now(timezone.utc) - delta).isoformat()
        # Respect whichever is MORE restrictive: the window's own cutoff,
        # or the "fresh start" baseline if one is set and is more recent.
        since = max(cutoff, baseline) if baseline else cutoff
    else:
        since = baseline
    perf = state_store.compute_live_performance(since=since, limit=2000)
    return {"window": window, "since": since, **perf}


# ── Backtest-vs-Live comparison (new Compare screen) — 2026-10-26 ───────
#
# v1, aggregate-level only: the latest completed walkforward run's own
# metrics (win rate %, total return %, trade count — whatever
# walkforward.py's build_metrics_table() produced, as formatted strings)
# placed next to a live/simulated performance summary computed the exact
# same way GET /api/dashboard does (state_store.compute_live_performance()),
# respecting the signals baseline above. This deliberately does NOT do
# trade-by-trade reconciliation (matching a specific live signal to a
# specific walkforward trade) — see PLAN.md's 2026-10-26 "brainstorm"
# section for why that's a bigger, separate piece of work (walkforward.py
# currently only returns trade_count, not the trade log itself, to
# pyquant_runs — persisting that is the prerequisite).

@app.get("/api/compare")
def get_compare():
    baseline = state_store.get_signals_baseline()
    live = state_store.compute_live_performance(since=baseline, limit=500)

    wf_runs = state_store.list_runs(run_type="walkforward", limit=1)
    latest_wf = wf_runs[0] if wf_runs and wf_runs[0].get("status") == "completed" else None

    return {
        "signals_baseline_at": baseline,
        "live": live,
        "latest_walkforward_run": latest_wf,
    }


@app.get("/api/compare/daily")
def get_compare_daily(run_id: Optional[int] = Query(None, description="Defaults to the latest completed walkforward run")):
    """2026-10-29: the day-bucketed Backtest-vs-Live comparison —
    the concrete next step compare.html's "brainstorm" section flagged
    as what v2 needs (pyquant_backtest_trades, added 2026-10-28, is the
    prerequisite that already shipped). See
    state_store.compute_comparison_buckets()'s docstring for the
    bucketing strategy and why it's day-granularity, not a 1:1 trade
    match. Not yet a verdict on strategy parity by itself — it's the
    data a future side-by-side chart/table reads from."""
    baseline = state_store.get_signals_baseline()
    return state_store.compute_comparison_buckets(run_id=run_id, since=baseline)


# No static-frontend mount here anymore — see this file's module
# docstring. Next.js (pages/, components/, lib/ at the repo root) is now
# the Vercel project's detected framework and serves every non-"/api/*"
# path itself; vercel.json's rewrite is what gets "/api/*" to this file
# in production. StaticFiles/the `web/` mount this file used to end with
# is gone along with `web/` itself (moved to `legacy_web/`, unused).

def _same_utc_hour(a: datetime, b: datetime) -> bool:
    """2026-11-03: the match criterion every lookup in
    _nearest_gate_states()/get_backtest_diagnostic_at() uses. Both sides
    of this comparison are fundamentally hourly — walkforward.py's bars
    and live's hourly_task() (run-guarded to at most once per hour) both
    key off an hour boundary — so a plain ±90-minute "nearest" match was
    needlessly loose and could pair two DIFFERENT hours' readings,
    producing a trend-disagreement in the UI that looked like a real
    model divergence but was actually just a matching bug."""
    au, bu = a.astimezone(timezone.utc), b.astimezone(timezone.utc)
    return (au.year, au.month, au.day, au.hour) == (bu.year, bu.month, bu.day, bu.hour)


def _nearest_gate_states(symbol: str, timestamp: str, run_id: Optional[int]):
    """Shared core of GET /api/compare/trade-alignment and GET
    /api/compare/gate-state (2026-11-03 — the latter is the same lookup
    without requiring an actual backtest trade to anchor it, for the
    Compare page's hour-level "state of both models" comparison that
    isn't tied to any specific executed trade). Returns
    (live_diagnostics, matching_signal, backtest_diagnostics).

    2026-11-03: tightened from ±90-minute nearest-match to an exact
    same-UTC-hour match — see _same_utc_hour()'s docstring."""
    clean_sym = "BTCUSDT" if "BTC" in symbol.upper() else "ETHUSDT"
    diag_sym = "BTC/USD" if "BTC" in symbol.upper() else "ETH/USD"
    bt_sym = "BTC" if "BTC" in symbol.upper() else "ETH"

    try:
        target_dt = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if target_dt.tzinfo is None:
            target_dt = target_dt.replace(tzinfo=timezone.utc)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid timestamp format: {e}")

    diagnostics = None
    try:
        history = state_store.list_diagnostic_history(symbol=diag_sym, limit=300)
        closest = None
        min_delta = float("inf")
        for h in history:
            try:
                h_dt = datetime.fromisoformat(h["ts"].replace("Z", "+00:00"))
                if h_dt.tzinfo is None:
                    h_dt = h_dt.replace(tzinfo=timezone.utc)
                if not _same_utc_hour(h_dt, target_dt):
                    continue
                delta = abs((h_dt - target_dt).total_seconds())
                if delta < min_delta:
                    min_delta = delta
                    closest = h
            except Exception:
                continue
        diagnostics = closest
    except Exception:
        pass

    matching_signal = None
    try:
        signals = state_store.list_signals(symbol=clean_sym, limit=300)
        best_s_delta = float("inf")
        for s in signals:
            try:
                s_dt = datetime.fromisoformat(s["opened_at"].replace("Z", "+00:00"))
                if s_dt.tzinfo is None:
                    s_dt = s_dt.replace(tzinfo=timezone.utc)
                if not _same_utc_hour(s_dt, target_dt):
                    continue
                delta = abs((s_dt - target_dt).total_seconds())
                if delta < best_s_delta:
                    best_s_delta = delta
                    matching_signal = s
            except Exception:
                continue
    except Exception:
        pass

    backtest_diagnostics = None
    if run_id is not None:
        try:
            backtest_diagnostics = state_store.get_backtest_diagnostic_at(run_id, bt_sym, timestamp)
        except Exception:
            pass

    return diagnostics, matching_signal, backtest_diagnostics


@app.get("/api/compare/trade-alignment")
def get_trade_alignment(
    symbol: str = Query(..., description="Asset symbol (e.g. BTCUSDT or BTC/USD)"),
    timestamp: str = Query(..., description="ISO entry timestamp of the backtest trade"),
    run_id: Optional[int] = Query(
        None,
        description="2026-11-03: when given, also returns this run's OWN backtest-side gate "
                    "diagnostics (vol/strict gate state) at this timestamp, from "
                    "pyquant_backtest_diagnostics — so the caller can show both models' gate "
                    "state side by side, not just live's.",
    ),
):
    """
    Finds the nearest live gate diagnostics and any recorded live signal
    within a +/- 90 minute window of a backtest trade to perform side-by-side
    reconciliation of model decisions.
    """
    diagnostics, matching_signal, backtest_diagnostics = _nearest_gate_states(symbol, timestamp, run_id)
    return {
        "symbol": symbol,
        "target_ts": timestamp,
        "live_diagnostics": diagnostics,
        "live_signal": matching_signal,
        "backtest_diagnostics": backtest_diagnostics,
    }


@app.get("/api/compare/gate-state")
def get_gate_state(
    symbol: str = Query(..., description="Asset symbol (e.g. BTCUSDT or BTC/USD)"),
    timestamp: str = Query(..., description="ISO timestamp for the signal-generation hour to inspect"),
    run_id: Optional[int] = Query(None, description="Backtest run to compare against, if any"),
):
    """2026-11-03: the Compare page's "state of both models for this
    hour" lookup — same nearest-match logic as
    GET /api/compare/trade-alignment, but for an arbitrary
    signal-generation hour rather than one anchored to an actual
    executed backtest trade (most hours never produce a trade at all —
    that's the normal, waiting-for-retrace case the owner specifically
    wants visibility into, not just the hours that fired)."""
    diagnostics, matching_signal, backtest_diagnostics = _nearest_gate_states(symbol, timestamp, run_id)
    return {
        "symbol": symbol,
        "target_ts": timestamp,
        "live_diagnostics": diagnostics,
        "live_signal": matching_signal,
        "backtest_diagnostics": backtest_diagnostics,
    }