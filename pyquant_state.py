"""
pyquant_state.py

Phase 1 (Pre-UI stabilization) — externalized state store.

Why this exists: pyq_p4.py and p4_utils.py keep several pieces of state on
local disk — `last_execution_timestamp.txt` / `minute_execution_timestamp.txt`
(duplicate-run guards), `active_trades.json` (PositionGuard's monitored
orders), and `optimal_params.json` (the daily optimizer's output). That's
fine for a single long-running process on a VPS, but it breaks under two
things this project is moving toward:

  1. Vercel's serverless functions are stateless between invocations —
     local disk writes from one invocation are not guaranteed to be there
     on the next.
  2. Upstash QStash delivers at-least-once, not exactly-once — a task can
     be triggered twice for what should be "the same hour" / "the same
     minute", and the old file-based guards used local mtime/content
     comparisons that aren't safe against two invocations racing each
     other.

This module gives both pyq_p4.py (run guards) and p4_utils.py
(PositionGuard state, optimal params) a single, atomic, externally-backed
place to read and write that state, with two backends:

  - SQLite (default) — a single file, fine for the current VPS/orchestra
    deployment, and for local development. No new infrastructure needed.
  - Postgres (set DATABASE_URL) — for the actual Vercel deployment, where
    local disk isn't durable across invocations. See the "Phase 1 — DB +
    QStash" step-by-step guide for how to provision this.

The public API is deliberately small and backend-agnostic: callers never
see SQL or a connection object.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from typing import Any, Optional

_DB_URL = os.environ.get("DATABASE_URL", "").strip()
_SQLITE_PATH = os.environ.get("PYQUANT_STATE_DB", "pyquant_state.sqlite3")

_lock = threading.Lock()
_pg_pool = None  # lazily created psycopg2 connection, Postgres backend only


def _using_postgres() -> bool:
    return bool(_DB_URL)


def db_ping() -> dict:
    """Unlike every other function in this module, this one does NOT
    swallow its exception — every read/write helper here (get_json(),
    list_runs(), is_trading_enabled(), etc.) is deliberately best-effort
    and returns a safe-looking default on ANY failure, by standing design
    (CLAUDE.md Section 7's "state-store writes from the engine are
    best-effort" rule, which the read side inherited too). That's correct
    for the trading engine (a logging hiccup must never block a trading
    decision) but it means a genuinely broken DATABASE_URL on the API
    side looks IDENTICAL to "legitimately no data yet" from every other
    endpoint — confirmed during the 2026-10-20 signal-visibility/
    backtest-502 investigation (`is_trading_enabled()` defaults to `True`
    on any failure; `list_runs()`/`get_json()` default to `[]`/`None`).
    This function exists specifically to answer "is the DB actually
    reachable, and if not, why" without that masking — exposed via
    `GET /api/health` (api/index.py)."""
    if not _using_postgres():
        return {"ok": True, "backend": "sqlite", "note": "DATABASE_URL is not set — using local SQLite."}
    try:
        with _pg_conn().cursor() as cur:
            # 2026-10-25: "ok": true alone wasn't enough to settle whether
            # the engine (GitHub Actions) and the API (Vercel) are
            # actually talking to the SAME database — both sides can
            # report a perfectly healthy, independently-working Postgres
            # connection while quietly pointing at two different ones.
            # current_database()/inet_server_addr()/inet_server_port()
            # are ground truth about which physical database was reached,
            # independent of what the connection string's text claims.
            # cron_runner.py calls this same function and writes these
            # same fields into its heartbeat payload (pyq_p4_cron_heartbeat)
            # — comparing GET /api/health's identity against GET
            # /api/heartbeat's "engine_db" field answers "same DB?" without
            # running anything locally (scripts/check_db_identity.py is
            # the heavier, fully independent cross-check for when this
            # in-product comparison itself is inconclusive, e.g. because
            # the engine side has never successfully written a heartbeat
            # at all).
            cur.execute("SELECT current_database(), inet_server_addr(), inet_server_port()")
            dbname, addr, port = cur.fetchone()
        return {
            "ok": True, "backend": "postgres",
            "database": dbname, "server_addr": str(addr) if addr is not None else None, "server_port": port,
        }
    except Exception as e:
        return {"ok": False, "backend": "postgres", "error": f"{type(e).__name__}: {e}"}


def _pg_conn():
    global _pg_pool
    if _pg_pool is None:
        try:
            import psycopg2  # local import: only required when DATABASE_URL is set
        except ImportError as e:
            raise ImportError(
                "DATABASE_URL is set but psycopg2 isn't installed. "
                "Run: pip install psycopg2-binary"
            ) from e
        _pg_pool = psycopg2.connect(_DB_URL)
        _pg_pool.autocommit = True
        _bootstrap_postgres(_pg_pool)
    return _pg_pool


def _bootstrap_postgres(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS pyquant_kv (
                key        TEXT PRIMARY KEY,
                value      TEXT NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS pyquant_run_guard (
                task       TEXT NOT NULL,
                bucket     TEXT NOT NULL,
                claimed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (task, bucket)
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS pyquant_signals (
                id              SERIAL PRIMARY KEY,
                symbol          TEXT NOT NULL,
                side            TEXT NOT NULL,
                entry_price     DOUBLE PRECISION NOT NULL,
                sl_price        DOUBLE PRECISION,
                tp_price        DOUBLE PRECISION,
                qty             DOUBLE PRECISION,
                entry_capital   DOUBLE PRECISION,
                expected_max_loss DOUBLE PRECISION,
                mode            TEXT NOT NULL DEFAULT 'live',
                status          TEXT NOT NULL DEFAULT 'open',
                outcome_price   DOUBLE PRECISION,
                realized_pnl    DOUBLE PRECISION,
                opened_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
                closed_at       TIMESTAMPTZ
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS pyquant_runs (
                id            SERIAL PRIMARY KEY,
                run_type      TEXT NOT NULL,
                symbol        TEXT,
                params        TEXT,
                metrics       TEXT NOT NULL,
                started_at    TIMESTAMPTZ,
                finished_at   TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        # Kaggle backtest-integration addition: a run now has a lifecycle
        # (queued -> running -> completed/failed) instead of only ever
        # being written once, complete, at the end (record_run()'s
        # original and still-valid use for daily_optimizer()/manual
        # walkforward.py runs). ADD COLUMN IF NOT EXISTS is safe to repeat
        # on every startup and a no-op for rows that predate this change
        # (they default to 'completed', which is correct — they really
        # were completed runs with no queued phase).
        cur.execute("ALTER TABLE pyquant_runs ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'completed'")
        cur.execute("ALTER TABLE pyquant_runs ADD COLUMN IF NOT EXISTS kaggle_ref TEXT")
        cur.execute("ALTER TABLE pyquant_runs ADD COLUMN IF NOT EXISTS error TEXT")
        # 2026-10-25 (PnL-by-percentage): see the matching SQLite ALTER
        # below for why this is additive/nullable rather than a
        # replacement for realized_pnl (a dollar figure) — existing rows
        # keep their old realized_pnl value, new closes get both.
        cur.execute("ALTER TABLE pyquant_signals ADD COLUMN IF NOT EXISTS realized_pnl_pct DOUBLE PRECISION")
        # 2026-10-31 ("ghosting"): a signal opened for a symbol while a
        # PREVIOUS signal on that same symbol is still open doesn't
        # represent new capital at risk — live/paper trading would still
        # have the prior trade's equity committed, so the two can't both
        # be "real" simultaneous positions the way the return-average math
        # assumes. Such a signal is still logged normally (visible on the
        # Signals page) but is flagged is_ghosted so
        # compute_live_performance()/compute_comparison_buckets() can
        # exclude it from win-rate/avg-return/trade-count math. Decided
        # by log_signal() itself at insert time (see its docstring).
        cur.execute("ALTER TABLE pyquant_signals ADD COLUMN IF NOT EXISTS is_ghosted BOOLEAN NOT NULL DEFAULT FALSE")
        # 2026-12-05 — Limit-fill validation (owner report: Telegram showed
        # a Limit signal declared filled, then a TP close ~5 minutes later,
        # which turned out to be impossible — the market price at signal
        # time was nowhere near either the entry or TP level, confirmed via
        # live diagnostics on real signals #138/#139). Root cause:
        # simulate_signal_entry() logged every signal as status='open'
        # (i.e. already filled) at entry_price immediately on generation,
        # with NO check that the market ever actually traded there — unlike
        # walkforward.py's validated is_fillable() (its FIX 1), which
        # rejects a Limit entry outright if the generating bar's range
        # never reached it. Worse, _check_signal_only_closes() then scanned
        # for TP/SL starting from that same generation instant, so if price
        # had already moved past the (unfilled) entry AND the TP by the time
        # the next tick ran, a fabricated instant "TP hit" was recorded.
        # order_type/filled_at let a Limit signal be logged immediately
        # (visible on the Signals page, per the original "log everything"
        # design) but held at status='pending_fill' — excluded from P&L
        # math — until price is actually observed to have reached
        # entry_price; only from that real fill moment does the TP/SL scan
        # window start. A Market order has order_type='Market' and is
        # filled immediately (filled_at=opened_at), exactly matching prior
        # behavior for that case.
        cur.execute("ALTER TABLE pyquant_signals ADD COLUMN IF NOT EXISTS order_type TEXT")
        cur.execute("ALTER TABLE pyquant_signals ADD COLUMN IF NOT EXISTS filled_at TIMESTAMPTZ")

        # 2026-10-28 — per-trade backtest data, the prerequisite PLAN.md's
        # 2026-10-27 Decisions entry named for a real Backtest-vs-Live
        # comparison: one row per simulated trade a walkforward run
        # produced (walkforward.py's own `all_trades` list, previously
        # discarded after compute_metrics() ran — never persisted past
        # the in-memory return value). Mirrors pyquant_signals' shape on
        # purpose so a future day/week-bucketed comparison can treat both
        # tables the same way.
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS pyquant_backtest_trades (
                id              SERIAL PRIMARY KEY,
                run_id          INTEGER NOT NULL REFERENCES pyquant_runs(id) ON DELETE CASCADE,
                symbol          TEXT NOT NULL,
                side            TEXT NOT NULL,
                entry_price     DOUBLE PRECISION NOT NULL,
                exit_price      DOUBLE PRECISION,
                tp_price        DOUBLE PRECISION,
                sl_price        DOUBLE PRECISION,
                qty             DOUBLE PRECISION,
                exit_leg        TEXT,
                profit          DOUBLE PRECISION,
                pnl_pct         DOUBLE PRECISION,
                entry_ts        TIMESTAMPTZ,
                exit_ts         TIMESTAMPTZ
            )
            """
        )
        cur.execute("CREATE INDEX IF NOT EXISTS pyquant_backtest_trades_run_id_idx ON pyquant_backtest_trades(run_id)")

        # 2026-11-02 — the real per-bar capital_curve walkforward.py
        # computes (one point per hourly bar across the whole walk-forward
        # window) was previously discarded the same way all_trades used to
        # be before pyquant_backtest_trades existed: returned from
        # run_walk_forward() and never written anywhere. The Backtest
        # page's equity chart had no choice but to reconstruct a curve
        # from persisted trades, and — when no trades were persisted
        # either (see record_backtest_trades()'s 2026-11-02 comment) —
        # fell all the way back to a straight 2-point line from initial
        # to final capital, which is the "PnL chart is just a straight
        # upward slope" symptom. One row per run; stored as a JSON array
        # of floats (a full 365-day run is ~8800 points, a few hundred KB
        # as JSON — fine for a single-owner tool, not worth a separate
        # table-per-point design).
        # TEXT, not JSONB, to match this module's existing convention for
        # every other JSON-shaped column (pyquant_runs.metrics/params) —
        # serialized/parsed in Python at the boundary rather than relying
        # on psycopg2's JSONB adapter, which needs an explicit Json()
        # wrapper to avoid a "can't adapt type 'list'" error on a plain
        # %s placeholder.
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS pyquant_backtest_curves (
                run_id   INTEGER PRIMARY KEY REFERENCES pyquant_runs(id) ON DELETE CASCADE,
                curve    TEXT NOT NULL
            )
            """
        )

        # 2026-10-31 — Signal Diagnostics HISTORY. Before this, pyq_p4.py's
        # _persist_signal_diagnostic() only ever overwrote a single
        # pyquant_kv blob per symbol (GET /api/heartbeat's
        # signal_diagnostics) — the Live Monitor page could only ever show
        # the latest tick, with no way to see a trend or spot a deviation
        # from backtest behavior over time (owner feedback, 2026-10-31).
        # This table is the append-only counterpart: one row per tick per
        # symbol, written alongside (not instead of) that existing KV
        # snapshot. Columns mirror SignalGenerator.last_diagnostic's keys
        # (p4_utils.py) directly — nothing new is computed, this just
        # stops discarding it every hour.
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS pyquant_diagnostics_history (
                id                  SERIAL PRIMARY KEY,
                symbol              TEXT NOT NULL,
                ts                  TIMESTAMPTZ NOT NULL DEFAULT now(),
                stage_reached       TEXT,
                signal_fired        BOOLEAN,
                trend               TEXT,
                price               DOUBLE PRECISION,
                pred                DOUBLE PRECISION,
                pct_diff            DOUBLE PRECISION,
                vol                 DOUBLE PRECISION,
                vol_gate_threshold  DOUBLE PRECISION,
                vol_gate_passed     BOOLEAN,
                strict_diff         DOUBLE PRECISION,
                strict_threshold    DOUBLE PRECISION,
                strict_gate_passed  BOOLEAN,
                error               TEXT
            )
            """
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS pyquant_diagnostics_history_symbol_ts_idx "
            "ON pyquant_diagnostics_history(symbol, ts DESC)"
        )
        # 2026-11-03 — tags which optimizer's parameters a given
        # diagnostic row was evaluated against ('p4_search' = today's
        # actual live-trading source by default, or 'walkforward' = the
        # shadow comparison source — see hourly_task()'s 2026-11-03
        # comment in pyq_p4.py for the full shadow-comparison design).
        # Defaults to 'p4_search' so every row written before this
        # column existed reads correctly as what it always was.
        cur.execute("ALTER TABLE pyquant_diagnostics_history ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'p4_search'")

        # 2026-11-03 — the backtest-side counterpart to
        # pyquant_diagnostics_history above: one row per bar per symbol
        # for a given run_id, with the SAME gate-diagnostic columns
        # (minus `error`, which walkforward.py's diagnose_gates() never
        # sets), computed by diagnose_gates() for every bar regardless
        # of whether a trade fired. Lets the Compare page/trade
        # drill-down show, hour by hour, whether the backtest's
        # optimized strict/stricts cleared the same gates live's
        # currently-deployed optimal_params did — the main thing that
        # explains "why didn't live fire when backtest did" (see
        # PLAN.md's 2026-11-03 note). `ts` here is the bar's real
        # historical timestamp (from the CSV), not a write-time
        # timestamp, so it lines up directly with
        # pyquant_diagnostics_history.ts for the same historical hour
        # if live happened to be running then, or just stands on its
        # own as the backtest's hour-by-hour trace otherwise.
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS pyquant_backtest_diagnostics (
                id                  SERIAL PRIMARY KEY,
                run_id              INTEGER NOT NULL REFERENCES pyquant_runs(id) ON DELETE CASCADE,
                symbol              TEXT NOT NULL,
                ts                  TIMESTAMPTZ NOT NULL,
                stage_reached       TEXT,
                signal_fired        BOOLEAN,
                trend               TEXT,
                price               DOUBLE PRECISION,
                pred                DOUBLE PRECISION,
                pct_diff            DOUBLE PRECISION,
                vol                 DOUBLE PRECISION,
                vol_gate_threshold  DOUBLE PRECISION,
                vol_gate_passed     BOOLEAN,
                strict_diff         DOUBLE PRECISION,
                strict_threshold    DOUBLE PRECISION,
                strict_gate_passed  BOOLEAN
            )
            """
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS pyquant_backtest_diagnostics_run_symbol_ts_idx "
            "ON pyquant_backtest_diagnostics(run_id, symbol, ts)"
        )

        # 2026-11-06 — expanded live-vs-backtest comparison: the raw band
        # values (high_pred/low_pred/buy_price/sell_price) and what data
        # window the UKF that produced this row was actually trained on
        # (train_window_start/end/bar_count). Previously only the gate
        # PASS/FAIL verdicts were persisted; a real comparison review
        # (2026-11-05/06) needed the underlying numbers and training
        # windows side by side, not just the verdicts, to tell a genuine
        # model divergence from a borderline/noise difference. Placed
        # AFTER both tables' own CREATE TABLE above (not before — see
        # the 2026-11-02 Postgres migration-ordering mistake this file
        # already warns about). Nullable — rows written before this
        # column existed simply read back as NULL.
        for _col, _type in (
            ("high_pred", "DOUBLE PRECISION"), ("low_pred", "DOUBLE PRECISION"),
            ("buy_price", "DOUBLE PRECISION"), ("sell_price", "DOUBLE PRECISION"),
            ("train_window_start", "TIMESTAMPTZ"), ("train_window_end", "TIMESTAMPTZ"),
            ("train_bar_count", "INTEGER"),
        ):
            cur.execute(f"ALTER TABLE pyquant_diagnostics_history ADD COLUMN IF NOT EXISTS {_col} {_type}")
            cur.execute(f"ALTER TABLE pyquant_backtest_diagnostics ADD COLUMN IF NOT EXISTS {_col} {_type}")

        # 2026-11-12 — diagnostic-only (never read by any trading decision)
        # UKF internal-state fields, added specifically to investigate the
        # confirmed live-only prediction drift documented in PLAN.md's
        # Active section (pred growing by an exactly-constant hourly
        # increment after a retrain, live only, never reproduced in
        # backtest on the same real dates). `ukf_velocity` is the
        # close-price filter's x[1] (constant-velocity) state component;
        # `ukf_p_price_var`/`ukf_p_velocity_var` are its P[0][0]/P[1][1]
        # diagonal variances. If the velocity term is frozen hour-to-hour
        # while its own variance sits at (or near) `_stabilise_P()`'s
        # 1e-6 floor, that's direct confirmation the Kalman gain has
        # collapsed and `.update()` can no longer move the state — the
        # leading suspect being the live-only persist/restore round-trip
        # through pyquant_kv (_persist_ukf_state()/_restore_ukf_state()
        # in pyq_p4.py), which backtest never exercises at all. Same
        # nullable/AFTER-the-CREATE-TABLE placement as the 2026-11-06 cols.
        for _col, _type in (
            ("ukf_velocity", "DOUBLE PRECISION"),
            ("ukf_p_price_var", "DOUBLE PRECISION"),
            ("ukf_p_velocity_var", "DOUBLE PRECISION"),
        ):
            cur.execute(f"ALTER TABLE pyquant_diagnostics_history ADD COLUMN IF NOT EXISTS {_col} {_type}")
            cur.execute(f"ALTER TABLE pyquant_backtest_diagnostics ADD COLUMN IF NOT EXISTS {_col} {_type}")

        # 2026-11-12, second pass — raw measurement actually fed into
        # step_ukf()'s .update() call each live tick (ddata['close']/
        # ['high']/['low'] in pyq_p4.py's hourly_task(), plus the bar's
        # own index/timestamp). Added to directly test one half of the
        # confirmed update()-is-a-no-op finding above: whether the real
        # measurement is fresh/changing every hour (pointing at the
        # update math / restored .P itself) or stale/duplicate (pointing
        # upstream at data_download()/ddata instead). LIVE-ONLY — not
        # meaningful for a backtest bar, so pyquant_backtest_diagnostics
        # does not get these columns at all (unlike every other diag
        # field added so far, which mirrors both tables).
        for _col, _type in (
            ("raw_close", "DOUBLE PRECISION"), ("raw_high", "DOUBLE PRECISION"),
            ("raw_low", "DOUBLE PRECISION"), ("raw_bar_ts", "TEXT"),
        ):
            cur.execute(f"ALTER TABLE pyquant_diagnostics_history ADD COLUMN IF NOT EXISTS {_col} {_type}")

        # 2026-11-13 — owner-directed interim workaround for the still-
        # unpinned update()-no-op bug above: hourly_task() now also trains
        # a completely fresh close/high/low UKF triplet from scratch every
        # tick (p4_utils.build_ukfs() on a freshly-fetched trailing 30-day
        # window — see pyq_p4._fresh_signal_ukf_predict()) and, when that
        # succeeds, uses THAT model's pred/high_pred/low_pred to drive
        # generate_signal()/my_signal instead of the persisted/restored
        # values — bypassing the live-only persist/restore round-trip
        # entirely for the actual tradeable signal. `fresh_pred`/
        # `fresh_high_pred`/`fresh_low_pred` are the values that path
        # produced this tick (NULL if it failed and the tick fell back to
        # the persisted-state values); `signal_source_pred` records which
        # one actually drove this tick's decision ("fresh" or
        # "persisted_fallback"). The existing ukf_handler()-on-persisted-
        # state call, ukf_velocity/raw_close snapshots etc. above are left
        # completely untouched by this — they keep collecting the exact
        # same bug-hunt diagnostics regardless of which source drove the
        # trade. LIVE-ONLY (no backtest equivalent — backtest already
        # trains fresh per simulated day by design, it never has a
        # persisted-state alternative to bypass).
        for _col, _type in (
            ("fresh_pred", "DOUBLE PRECISION"), ("fresh_high_pred", "DOUBLE PRECISION"),
            ("fresh_low_pred", "DOUBLE PRECISION"), ("signal_source_pred", "TEXT"),
        ):
            cur.execute(f"ALTER TABLE pyquant_diagnostics_history ADD COLUMN IF NOT EXISTS {_col} {_type}")


@contextmanager
def _sqlite_conn():
    conn = sqlite3.connect(_SQLITE_PATH, timeout=10)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS pyquant_kv ("
            "  key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS pyquant_run_guard ("
            "  task TEXT NOT NULL, bucket TEXT NOT NULL, claimed_at TEXT NOT NULL,"
            "  PRIMARY KEY (task, bucket))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS pyquant_signals ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  symbol TEXT NOT NULL, side TEXT NOT NULL, entry_price REAL NOT NULL,"
            "  sl_price REAL, tp_price REAL, qty REAL, entry_capital REAL,"
            "  expected_max_loss REAL, mode TEXT NOT NULL DEFAULT 'live',"
            "  status TEXT NOT NULL DEFAULT 'open', outcome_price REAL,"
            "  realized_pnl REAL, opened_at TEXT NOT NULL, closed_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS pyquant_runs ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  run_type TEXT NOT NULL, symbol TEXT, params TEXT, metrics TEXT NOT NULL,"
            "  started_at TEXT, finished_at TEXT NOT NULL)"
        )
        # Kaggle backtest-integration addition — see the matching Postgres
        # comment above. SQLite's ADD COLUMN has no IF NOT EXISTS, so this
        # is tried once per connection and the "duplicate column" error is
        # swallowed on every call after the first.
        for _ddl in (
            "ALTER TABLE pyquant_runs ADD COLUMN status TEXT NOT NULL DEFAULT 'completed'",
            "ALTER TABLE pyquant_runs ADD COLUMN kaggle_ref TEXT",
            "ALTER TABLE pyquant_runs ADD COLUMN error TEXT",
            "ALTER TABLE pyquant_signals ADD COLUMN realized_pnl_pct REAL",
            "ALTER TABLE pyquant_signals ADD COLUMN is_ghosted INTEGER NOT NULL DEFAULT 0",
            # 2026-12-05 — see the matching Postgres ALTER's comment above.
            "ALTER TABLE pyquant_signals ADD COLUMN order_type TEXT",
            "ALTER TABLE pyquant_signals ADD COLUMN filled_at TEXT",
        ):
            try:
                conn.execute(_ddl)
            except sqlite3.OperationalError:
                pass  # column already exists

        # 2026-10-28 — see the matching Postgres CREATE TABLE above for
        # the full rationale (per-trade backtest data).
        conn.execute(
            "CREATE TABLE IF NOT EXISTS pyquant_backtest_trades ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  run_id INTEGER NOT NULL, symbol TEXT NOT NULL, side TEXT NOT NULL,"
            "  entry_price REAL NOT NULL, exit_price REAL, tp_price REAL, sl_price REAL,"
            "  qty REAL, exit_leg TEXT, profit REAL, pnl_pct REAL,"
            "  entry_ts TEXT, exit_ts TEXT)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS pyquant_backtest_trades_run_id_idx ON pyquant_backtest_trades(run_id)")

        # 2026-11-02 — see the matching Postgres CREATE TABLE above for the
        # full rationale (real per-bar capital_curve persistence).
        conn.execute(
            "CREATE TABLE IF NOT EXISTS pyquant_backtest_curves ("
            "  run_id INTEGER PRIMARY KEY, curve TEXT NOT NULL)"
        )

        # 2026-10-31 — see the matching Postgres CREATE TABLE above for the
        # full rationale (Signal Diagnostics history).
        conn.execute(
            "CREATE TABLE IF NOT EXISTS pyquant_diagnostics_history ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  symbol TEXT NOT NULL, ts TEXT NOT NULL,"
            "  stage_reached TEXT, signal_fired INTEGER, trend TEXT,"
            "  price REAL, pred REAL, pct_diff REAL, vol REAL,"
            "  vol_gate_threshold REAL, vol_gate_passed INTEGER,"
            "  strict_diff REAL, strict_threshold REAL, strict_gate_passed INTEGER,"
            "  error TEXT)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS pyquant_diagnostics_history_symbol_ts_idx "
            "ON pyquant_diagnostics_history(symbol, ts DESC)"
        )
        try:
            conn.execute("ALTER TABLE pyquant_diagnostics_history ADD COLUMN source TEXT NOT NULL DEFAULT 'p4_search'")
        except sqlite3.OperationalError:
            pass  # column already exists

        # 2026-11-03 — see the matching Postgres CREATE TABLE above for the
        # full rationale (backtest-side per-bar gate diagnostics).
        conn.execute(
            "CREATE TABLE IF NOT EXISTS pyquant_backtest_diagnostics ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  run_id INTEGER NOT NULL, symbol TEXT NOT NULL, ts TEXT NOT NULL,"
            "  stage_reached TEXT, signal_fired INTEGER, trend TEXT,"
            "  price REAL, pred REAL, pct_diff REAL, vol REAL,"
            "  vol_gate_threshold REAL, vol_gate_passed INTEGER,"
            "  strict_diff REAL, strict_threshold REAL, strict_gate_passed INTEGER)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS pyquant_backtest_diagnostics_run_symbol_ts_idx "
            "ON pyquant_backtest_diagnostics(run_id, symbol, ts)"
        )
        # 2026-11-06 — see the matching Postgres ALTER block above for the
        # full rationale. SQLite has no ADD COLUMN IF NOT EXISTS, so each
        # is tried once per connection and "duplicate column" swallowed.
        for _tbl in ("pyquant_diagnostics_history", "pyquant_backtest_diagnostics"):
            for _col in ("high_pred REAL", "low_pred REAL", "buy_price REAL",
                         "sell_price REAL", "train_window_start TEXT",
                         "train_window_end TEXT", "train_bar_count INTEGER",
                         # 2026-11-12 — see the matching Postgres ALTER block
                         # above for the full rationale (UKF-internal-state
                         # drift-investigation diagnostics).
                         "ukf_velocity REAL", "ukf_p_price_var REAL",
                         "ukf_p_velocity_var REAL"):
                try:
                    conn.execute(f"ALTER TABLE {_tbl} ADD COLUMN {_col}")
                except sqlite3.OperationalError:
                    pass  # column already exists
        # 2026-11-12, second pass — see the matching Postgres ALTER block
        # above: raw measurement fed into step_ukf()'s .update() each
        # live tick. LIVE-ONLY, pyquant_diagnostics_history only.
        for _col in ("raw_close REAL", "raw_high REAL", "raw_low REAL", "raw_bar_ts TEXT"):
            try:
                conn.execute(f"ALTER TABLE pyquant_diagnostics_history ADD COLUMN {_col}")
            except sqlite3.OperationalError:
                pass  # column already exists
        # 2026-11-13 — see the matching Postgres ALTER block above: fresh
        # from-scratch UKF predict values + which source actually drove
        # each tick's signal. LIVE-ONLY, pyquant_diagnostics_history only.
        for _col in ("fresh_pred REAL", "fresh_high_pred REAL", "fresh_low_pred REAL",
                     "signal_source_pred TEXT"):
            try:
                conn.execute(f"ALTER TABLE pyquant_diagnostics_history ADD COLUMN {_col}")
            except sqlite3.OperationalError:
                pass  # column already exists
        yield conn
        conn.commit()
    finally:
        conn.close()


# ── Generic key/value state (PositionGuard's monitored_orders, optimal_params) ──

def get_json(key: str, default: Optional[dict] = None) -> Any:
    """Reads a JSON-serializable value by key. Returns `default` if absent or on error."""
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute("SELECT value FROM pyquant_kv WHERE key = %s", (key,))
                row = cur.fetchone()
                return json.loads(row[0]) if row else default
        with _lock, _sqlite_conn() as conn:
            row = conn.execute("SELECT value FROM pyquant_kv WHERE key = ?", (key,)).fetchone()
            return json.loads(row[0]) if row else default
    except Exception:
        return default


def set_json(key: str, value: Any) -> None:
    """Upserts a JSON-serializable value by key."""
    payload = json.dumps(value, default=str)
    now = datetime.now(timezone.utc).isoformat()
    if _using_postgres():
        with _pg_conn().cursor() as cur:
            cur.execute(
                "INSERT INTO pyquant_kv (key, value, updated_at) VALUES (%s, %s, now()) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
                (key, payload),
            )
        return
    with _lock, _sqlite_conn() as conn:
        conn.execute(
            "INSERT INTO pyquant_kv (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key, payload, now),
        )


# ── Run guards (idempotency for QStash's at-least-once delivery) ────────────

def try_claim_run(task: str, bucket: str) -> bool:
    """
    Atomically claims `bucket` (e.g. "2026-10-13T14:00" for an hourly task,
    "2026-10-13T14:37" for a minute task) for `task`. Returns True the
    FIRST time a given (task, bucket) pair is claimed, False on every
    subsequent attempt — including a QStash retry of the same delivery, or
    two invocations racing each other. Replaces
    has_function_run_this_hour()/has_function_run_this_minute()'s
    file-timestamp comparison, which only worked for a single process
    reading its own local disk.
    """
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    "INSERT INTO pyquant_run_guard (task, bucket, claimed_at) "
                    "VALUES (%s, %s, now()) ON CONFLICT (task, bucket) DO NOTHING "
                    "RETURNING task",
                    (task, bucket),
                )
                return cur.fetchone() is not None
        with _lock, _sqlite_conn() as conn:
            try:
                conn.execute(
                    "INSERT INTO pyquant_run_guard (task, bucket, claimed_at) VALUES (?, ?, ?)",
                    (task, bucket, datetime.now(timezone.utc).isoformat()),
                )
                return True
            except sqlite3.IntegrityError:
                return False
    except Exception:
        # State store unreachable: fail OPEN (allow the run) rather than
        # silently never running the strategy — matches the old file-based
        # guard's behavior of "assume not run yet" on read error. Logged by
        # the caller, which has a logger; this module intentionally has none.
        return True


def current_hour_bucket(now: Optional[datetime] = None) -> str:
    now = now or datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H")


def current_minute_bucket(now: Optional[datetime] = None) -> str:
    now = now or datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M")


def current_15min_bucket(now: Optional[datetime] = None) -> str:
    """
    GitHub Actions cron migration: fifteen_minute_task() previously relied
    purely on p4_orchestra.py's schedule library calling it at exactly
    :00/:15/:30/:45 within one continuous process — it had no bucket guard
    of its own. A cron-triggered process that calls it unconditionally on
    every 5-minute tick needs this guard so it still only actually runs
    once per 15-minute window instead of 3x too often.
    """
    now = now or datetime.now(timezone.utc)
    floored_minute = (now.minute // 15) * 15
    return now.strftime("%Y-%m-%dT%H:") + f"{floored_minute:02d}"


def current_day_bucket(now: Optional[datetime] = None) -> str:
    """Same rationale as current_15min_bucket(), for daily_optimizer()."""
    now = now or datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%d")


# ── Signals (Phase 2 — UI "Signals"/"Live Monitor" screens) ─────────────────
#
# One row per entry taken (or, in paper mode, simulated). Written by
# pyq_p4.py at signal-execution time (status="open") and updated when
# PositionGuard/check_open_position closes it (status="closed_tp" /
# "closed_sl" / "closed_manual", realized_pnl, outcome_price, closed_at).
# This is purely additive logging — nothing here feeds back into trading
# decisions, so it is safe to exercise with ordinary local tests without
# touching the live engine.

def log_signal(
    symbol: str,
    side: str,
    entry_price: float,
    sl_price: Optional[float] = None,
    tp_price: Optional[float] = None,
    qty: Optional[float] = None,
    entry_capital: Optional[float] = None,
    expected_max_loss: Optional[float] = None,
    mode: str = "live",
    order_type: Optional[str] = None,
) -> Optional[int]:
    """Records a newly-opened signal/position. Returns its row id, or None on error.

    "Ghosting" (2026-10-31): before inserting, checks whether `symbol`
    already has an unclosed ('open') row. If so, the real-world/paper
    equity for that symbol is still committed to the earlier trade, so
    this new one can't represent independently-at-risk capital — it's
    still inserted (so it's visible on the Signals page and its own
    TP/SL can still be tracked/closed normally) but flagged
    is_ghosted=True so compute_live_performance()/
    compute_comparison_buckets() exclude it from win-rate/avg-return/
    trade-count math. This check is a deliberate alternative to blocking
    generation outright: it's driven by this state store's own view of
    what's open (reliable regardless of exchange connectivity) rather
    than a live Binance position lookup.

    `order_type` (2026-12-05, Limit-fill validation — see the ALTER
    TABLE comment above for the full incident): a "Limit" order hasn't
    actually traded yet by construction (generate_signal() only sets
    order_type='Limit' when the current price hasn't reached the
    predicted entry level) — so it's inserted at status='pending_fill'
    with filled_at=NULL rather than 'open', and is excluded from
    has_open_signal()'s ghosting check and compute_live_performance()'s
    P&L math until a later tick confirms the market actually reached
    entry_price (see mark_signal_filled()). Anything else (None,
    "Market") is filled immediately exactly as before — zero behavior
    change for that case."""
    now = datetime.now(timezone.utc).isoformat()
    is_pending = (order_type == "Limit")
    initial_status = "pending_fill" if is_pending else "open"
    try:
        is_ghosted = has_open_signal(symbol)
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    "INSERT INTO pyquant_signals "
                    "(symbol, side, entry_price, sl_price, tp_price, qty, entry_capital, "
                    " expected_max_loss, mode, status, opened_at, is_ghosted, order_type, filled_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now(),%s,%s,%s) RETURNING id",
                    (symbol, side, entry_price, sl_price, tp_price, qty, entry_capital,
                     expected_max_loss, mode, initial_status, is_ghosted, order_type,
                     None if is_pending else datetime.now(timezone.utc)),
                )
                return cur.fetchone()[0]
        with _lock, _sqlite_conn() as conn:
            cur = conn.execute(
                "INSERT INTO pyquant_signals "
                "(symbol, side, entry_price, sl_price, tp_price, qty, entry_capital, "
                " expected_max_loss, mode, status, opened_at, is_ghosted, order_type, filled_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (symbol, side, entry_price, sl_price, tp_price, qty, entry_capital,
                 expected_max_loss, mode, initial_status, now, is_ghosted, order_type,
                 None if is_pending else now),
            )
            return cur.lastrowid
    except Exception:
        return None


def mark_signal_filled(signal_id: int, filled_at_iso: Optional[str] = None) -> None:
    """2026-12-05 — transitions a status='pending_fill' row to 'open' once
    a later tick confirms price actually reached entry_price (see
    log_signal()'s order_type docstring). `filled_at` is set to the
    detection moment (now, if not given) — _check_signal_only_closes()'s
    TP/SL scan window starts there, never at the original opened_at, so
    price action from before the real fill can never be credited toward
    a close. Best-effort like every other write here."""
    ts = filled_at_iso or datetime.now(timezone.utc).isoformat()
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    "UPDATE pyquant_signals SET status='open', filled_at=%s WHERE id=%s AND status='pending_fill'",
                    (ts, signal_id),
                )
            return
        with _lock, _sqlite_conn() as conn:
            conn.execute(
                "UPDATE pyquant_signals SET status='open', filled_at=? WHERE id=? AND status='pending_fill'",
                (ts, signal_id),
            )
    except Exception:
        pass


def expire_unfilled_signal(signal_id: int) -> None:
    """2026-12-05 — a pending_fill row whose entry price was never reached
    within a reasonable window (see pyq_p4.py's _check_pending_fills(),
    24h) is closed out as 'expired_unfilled' rather than left open
    forever — a real resting Limit order would eventually be cancelled
    too. Excluded from every P&L aggregate by virtue of not matching
    'closed_%' (see compute_live_performance()/compute_comparison_buckets()'s
    status filters) — it never traded, so it isn't a win, a loss, or an
    open position."""
    now = datetime.now(timezone.utc).isoformat()
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    "UPDATE pyquant_signals SET status='expired_unfilled', closed_at=now() "
                    "WHERE id=%s AND status='pending_fill'",
                    (signal_id,),
                )
            return
        with _lock, _sqlite_conn() as conn:
            conn.execute(
                "UPDATE pyquant_signals SET status='expired_unfilled', closed_at=? "
                "WHERE id=? AND status='pending_fill'",
                (now, signal_id),
            )
    except Exception:
        pass


def has_open_signal(symbol: str) -> bool:
    """True iff `symbol` has a row in pyquant_signals with status='open'.
    Used by log_signal() for "ghosting" overlapping signals; best-effort
    like every other read here — an error degrades to False (not
    ghosted) rather than raising, since this runs inline in the
    signal-logging path."""
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM pyquant_signals WHERE symbol = %s AND status = 'open' LIMIT 1",
                    (symbol,),
                )
                return cur.fetchone() is not None
        with _lock, _sqlite_conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM pyquant_signals WHERE symbol = ? AND status = 'open' LIMIT 1",
                (symbol,),
            ).fetchone()
            return row is not None
    except Exception:
        return False


def update_signal_outcome(
    signal_id: int,
    status: str,
    outcome_price: Optional[float] = None,
    realized_pnl: Optional[float] = None,
    realized_pnl_pct: Optional[float] = None,
    closed_at_iso: Optional[str] = None,
) -> None:
    """Marks a signal closed (status e.g. "closed_tp"/"closed_sl"/"closed_manual").

    realized_pnl_pct (2026-10-25, PnL-by-percentage): a leveraged
    price-return fraction (pyquant_signal_math.outcome_pct()) — kept
    alongside the original dollar-based realized_pnl rather than
    replacing it, since realized_pnl is still meaningful in paper/live
    mode (a real wallet-balance delta) and some callers only have one of
    the two figures available.

    `closed_at_iso` (2026-12-05, chronological exit pinpointing — owner
    request to use minute-level data to find exactly which of TP/SL hit
    first rather than an aggregate check over the whole window): when
    pyq_p4.py's _walk_signal_exit() has walked real per-minute bars and
    found the exact bar the exit happened in, it passes that bar's own
    timestamp here instead of leaving this to default to "now" (the tick
    that merely noticed it) — so closed_at reflects when the trade
    actually closed, not when this best-effort check happened to run."""
    now = closed_at_iso or datetime.now(timezone.utc).isoformat()
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    "UPDATE pyquant_signals SET status=%s, outcome_price=%s, "
                    "realized_pnl=%s, realized_pnl_pct=%s, closed_at=%s WHERE id=%s",
                    (status, outcome_price, realized_pnl, realized_pnl_pct, now, signal_id),
                )
            return
        with _lock, _sqlite_conn() as conn:
            conn.execute(
                "UPDATE pyquant_signals SET status=?, outcome_price=?, "
                "realized_pnl=?, realized_pnl_pct=?, closed_at=? WHERE id=?",
                (status, outcome_price, realized_pnl, realized_pnl_pct, now, signal_id),
            )
    except Exception:
        pass  # logging is best-effort; never let it break the trading path


def _row_timestamps_to_iso(d: dict, keys: tuple) -> dict:
    """Postgres (psycopg2) returns a native `datetime.datetime` object for a
    TIMESTAMP(TZ) column — SQLite returns a plain `str` for the same column
    (it has no native datetime type). Every caller that does
    `datetime.fromisoformat(row["opened_at"])` (baseline/"fresh start"
    filtering — `_after_baseline()` in api/index.py, `since` filtering in
    compute_live_performance() below) was written and tested only against
    SQLite, where that call works. On Postgres it silently raises
    `TypeError: fromisoformat: argument must be str`, caught by a bare
    `except Exception: ...` at each call site that was written to tolerate
    a malformed/missing timestamp — not a wrong *type* — and so degrades to
    "treat as in range" / "count everything", not a crash. Net effect in
    production: the "fresh start" baseline (Settings page / self-heal in
    get_signals_baseline()) silently filtered NOTHING, which is exactly
    the reported "$6 still shows after clicking Start Fresh From Now" bug.
    Fixed at the source instead of patching every comparison call site:
    normalize every row's timestamp columns to an ISO string right here,
    so every consumer — this module's own comparisons, and the JSON API
    layer, which already did this implicitly via FastAPI's encoder — sees
    the same plain-string type regardless of backend."""
    for k in keys:
        v = d.get(k)
        if isinstance(v, datetime):
            d[k] = v.isoformat()
    return d


def list_signals(symbol: Optional[str] = None, status: Optional[str] = None, limit: int = 200) -> list[dict]:
    """Returns recent signals, newest first, optionally filtered by symbol/status."""
    where, params = [], []
    if symbol:
        where.append("symbol = %s" if _using_postgres() else "symbol = ?")
        params.append(symbol)
    if status:
        where.append("status = %s" if _using_postgres() else "status = ?")
        params.append(status)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    cols = ["id", "symbol", "side", "entry_price", "sl_price", "tp_price", "qty",
            "entry_capital", "expected_max_loss", "mode", "status", "outcome_price",
            "realized_pnl", "realized_pnl_pct", "opened_at", "closed_at", "is_ghosted",
            "order_type", "filled_at"]
    ts_cols = ("opened_at", "closed_at", "filled_at")
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    f"SELECT {','.join(cols)} FROM pyquant_signals{clause} "
                    f"ORDER BY id DESC LIMIT %s", (*params, limit),
                )
                return [_row_timestamps_to_iso(dict(zip(cols, row)), ts_cols) for row in cur.fetchall()]
        with _lock, _sqlite_conn() as conn:
            rows = conn.execute(
                f"SELECT {','.join(cols)} FROM pyquant_signals{clause} "
                f"ORDER BY id DESC LIMIT ?", (*params, limit),
            ).fetchall()
            return [_row_timestamps_to_iso(dict(zip(cols, row)), ts_cols) for row in rows]
    except Exception:
        return []


def get_signal(signal_id: int) -> Optional[dict]:
    """2026-11-13 (Signals page row click-through) — single signal row
    by id, with the same column set list_signals() selects (already
    everything on pyquant_signals the UI shows anywhere, including
    tp_price/sl_price/qty/entry_capital/expected_max_loss). Returns
    None if not found or on error."""
    cols = ["id", "symbol", "side", "entry_price", "sl_price", "tp_price", "qty",
            "entry_capital", "expected_max_loss", "mode", "status", "outcome_price",
            "realized_pnl", "realized_pnl_pct", "opened_at", "closed_at", "is_ghosted",
            "order_type", "filled_at"]
    ts_cols = ("opened_at", "closed_at", "filled_at")
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(f"SELECT {','.join(cols)} FROM pyquant_signals WHERE id = %s", (signal_id,))
                row = cur.fetchone()
                return _row_timestamps_to_iso(dict(zip(cols, row)), ts_cols) if row else None
        with _lock, _sqlite_conn() as conn:
            row = conn.execute(f"SELECT {','.join(cols)} FROM pyquant_signals WHERE id = ?", (signal_id,)).fetchone()
            return _row_timestamps_to_iso(dict(zip(cols, row)), ts_cols) if row else None
    except Exception:
        return None


# ── Runs (Phase 2 — UI "Backtest" screen: walkforward + daily-optimizer runs) ─

def record_run(
    run_type: str,
    metrics: dict,
    symbol: Optional[str] = None,
    params: Optional[dict] = None,
    started_at: Optional[str] = None,
) -> Optional[int]:
    """
    Records a completed walkforward/backtest/optimizer run. `run_type` is a
    free-form label (e.g. "walkforward", "daily_optimizer"). `metrics` is
    whatever compute_metrics()-style dict the caller has (win rate, total
    pnl, sharpe, max drawdown, trade count, etc.) — stored as JSON, read
    back parsed by the API layer.
    """
    now = datetime.now(timezone.utc).isoformat()
    metrics_json = json.dumps(metrics, default=str)
    params_json = json.dumps(params, default=str) if params is not None else None
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    "INSERT INTO pyquant_runs (run_type, symbol, params, metrics, started_at, finished_at) "
                    "VALUES (%s,%s,%s,%s,%s,now()) RETURNING id",
                    (run_type, symbol, params_json, metrics_json, started_at),
                )
                return cur.fetchone()[0]
        with _lock, _sqlite_conn() as conn:
            cur = conn.execute(
                "INSERT INTO pyquant_runs (run_type, symbol, params, metrics, started_at, finished_at) "
                "VALUES (?,?,?,?,?,?)",
                (run_type, symbol, params_json, metrics_json, started_at, now),
            )
            return cur.lastrowid
    except Exception:
        return None


_RUN_COLUMNS = ["id", "run_type", "symbol", "params", "metrics", "started_at", "finished_at", "status", "kaggle_ref", "error"]


def _row_to_run(row: tuple) -> dict:
    d = dict(zip(_RUN_COLUMNS, row))
    try:
        d["metrics"] = json.loads(d["metrics"]) if d["metrics"] else {}
    except Exception:
        pass
    try:
        d["params"] = json.loads(d["params"]) if d["params"] else None
    except Exception:
        pass
    # Same Postgres-vs-SQLite datetime-object-vs-string trap as
    # list_signals()'s _row_timestamps_to_iso() above — normalize
    # defensively so any future Python-side comparison on these (there
    # is none today; the modal/table display is pure frontend
    # fmtTime()) doesn't silently no-op the same way.
    return _row_timestamps_to_iso(d, ("started_at", "finished_at"))


def _reap_stale_runs() -> None:
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=45)).isoformat()
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    "UPDATE pyquant_runs SET status = 'failed', "
                    "error = 'Execution timed out or runner interrupted (45m TTL expired)', "
                    "finished_at = now() WHERE status IN ('queued', 'running') AND finished_at < %s",
                    (cutoff,),
                )
        else:
            with _lock, _sqlite_conn() as conn:
                now_str = datetime.now(timezone.utc).isoformat()
                conn.execute(
                    "UPDATE pyquant_runs SET status = 'failed', "
                    "error = 'Execution timed out or runner interrupted (45m TTL expired)', "
                    "finished_at = ? WHERE status IN ('queued', 'running') AND finished_at < ?",
                    (now_str, cutoff),
                )
    except Exception:
        pass
  
  
def _clean_val(v):
    if v is None:
        return None
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    return v

def record_backtest_trades(run_id: int, trades: list) -> int:
    """Persists per-trade backtest rows. 2026-11-02: previously used a
    single executemany() call for the whole batch — in Postgres (and
    sqlite's executemany), one row that violates a constraint (e.g. a
    NOT NULL column getting None from a malformed trade dict) aborts
    the ENTIRE statement, silently dropping every other trade in the
    run too. This is the confirmed root cause of runs whose metrics
    report real trade counts (e.g. 267) but persist 0 rows, which then
    made the UI's equity chart fall back to its 2-point
    straight-line-from-summary rendering and the trades log show the
    generic "run predates per-trade logging" message on a run that
    didn't actually predate it. Insert rows individually instead, so
    one bad row is skipped (and logged) without losing the rest."""
    if not trades:
        return 0
    cols = ["run_id", "symbol", "side", "entry_price", "exit_price", "tp_price",
            "sl_price", "qty", "exit_leg", "profit", "pnl_pct", "entry_ts", "exit_ts"]
    rows = [tuple(_clean_val(run_id if c == "run_id" else t.get(c)) for c in cols) for t in trades]
    import logging
    log = logging.getLogger("pyquant.state")
    inserted = 0
    failed = 0
    try:
        if _using_postgres():
            placeholders = ",".join(["%s"] * len(cols))
            sql = f"INSERT INTO pyquant_backtest_trades ({','.join(cols)}) VALUES ({placeholders})"
            with _pg_conn().cursor() as cur:
                for row in rows:
                    try:
                        cur.execute(sql, row)
                        inserted += 1
                    except Exception as e:
                        failed += 1
                        log.error(f"record_backtest_trades: skipped one row for run {run_id}: {e}")
        else:
            placeholders = ",".join(["?"] * len(cols))
            sql = f"INSERT INTO pyquant_backtest_trades ({','.join(cols)}) VALUES ({placeholders})"
            with _lock, _sqlite_conn() as conn:
                for row in rows:
                    try:
                        conn.execute(sql, row)
                        inserted += 1
                    except Exception as e:
                        failed += 1
                        log.error(f"record_backtest_trades: skipped one row for run {run_id}: {e}")
    except Exception as e:
        log.error(f"record_backtest_trades: failed for run {run_id}: {e}")
    if failed:
        log.error(f"record_backtest_trades: run {run_id} persisted {inserted}/{len(rows)} rows ({failed} skipped).")
    return inserted

def get_backtest_trades(run_id: int) -> list[dict]:
    """Returns every persisted trade for one backtest run, oldest first."""
    cols = ["id", "run_id", "symbol", "side", "entry_price", "exit_price", "tp_price",
            "sl_price", "qty", "exit_leg", "profit", "pnl_pct", "entry_ts", "exit_ts"]
    ts_cols = ("entry_ts", "exit_ts")
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    f"SELECT {','.join(cols)} FROM pyquant_backtest_trades "
                    f"WHERE run_id = %s ORDER BY id ASC", (run_id,),
                )
                return [_row_timestamps_to_iso(dict(zip(cols, row)), ts_cols) for row in cur.fetchall()]
        with _lock, _sqlite_conn() as conn:
            rows = conn.execute(
                f"SELECT {','.join(cols)} FROM pyquant_backtest_trades "
                f"WHERE run_id = ? ORDER BY id ASC", (run_id,),
            ).fetchall()
            return [_row_timestamps_to_iso(dict(zip(cols, row)), ts_cols) for row in rows]
    except Exception:
        return []


def record_capital_curve(run_id: int, curve: list) -> bool:
    """Persists the real per-bar capital_curve walkforward.py computes
    for one run (2026-11-02) — see pyquant_backtest_curves' CREATE TABLE
    comment for why. Upserts (a re-run of the same run_id, if that ever
    happens, replaces rather than duplicates). Best-effort, like every
    writer in this module: a failure here must never stop a run from
    being marked completed."""
    if not curve:
        return False
    cleaned = [_clean_val(c) for c in curve]
    payload = json.dumps(cleaned, default=str)
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    "INSERT INTO pyquant_backtest_curves (run_id, curve) VALUES (%s, %s) "
                    "ON CONFLICT (run_id) DO UPDATE SET curve = EXCLUDED.curve",
                    (run_id, payload),
                )
            return True
        with _lock, _sqlite_conn() as conn:
            conn.execute(
                "INSERT INTO pyquant_backtest_curves (run_id, curve) VALUES (?, ?) "
                "ON CONFLICT (run_id) DO UPDATE SET curve = excluded.curve",
                (run_id, payload),
            )
            return True
    except Exception as e:
        import logging
        logging.getLogger("pyquant.state").error(f"record_capital_curve failed for run {run_id}: {e}")
        return False


def get_capital_curve(run_id: int) -> list:
    """Returns the persisted per-bar capital_curve for one run, or []
    if none was recorded (older runs, or a non-fatal write failure)."""
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute("SELECT curve FROM pyquant_backtest_curves WHERE run_id = %s", (run_id,))
                row = cur.fetchone()
                return json.loads(row[0]) if row else []
        with _lock, _sqlite_conn() as conn:
            row = conn.execute(
                "SELECT curve FROM pyquant_backtest_curves WHERE run_id = ?", (run_id,)
            ).fetchone()
            return json.loads(row[0]) if row else []
    except Exception:
        return []


_BACKTEST_DIAG_COLS = [
    "symbol", "ts", "stage_reached", "signal_fired", "trend", "price", "pred",
    "pct_diff", "vol", "vol_gate_threshold", "vol_gate_passed",
    "strict_diff", "strict_threshold", "strict_gate_passed",
    # 2026-11-06 — see the matching CREATE TABLE/ALTER comment for why
    # these were added (expanded live-vs-backtest comparison).
    "high_pred", "low_pred", "buy_price", "sell_price",
    "train_window_start", "train_window_end", "train_bar_count",
    # 2026-11-12 — see the matching CREATE TABLE/ALTER comment for why
    # these were added (UKF-drift investigation: internal filter state).
    "ukf_velocity", "ukf_p_price_var", "ukf_p_velocity_var",
]


def record_backtest_diagnostics(run_id: int, diagnostics: list) -> int:
    """Persists per-bar gate diagnostics for one backtest run (2026-11-03)
    — see pyquant_backtest_diagnostics' CREATE TABLE comment. Same
    per-row-insert resilience as record_backtest_trades() (one bad row
    skipped and logged, not the whole batch) for the same reason: this
    can be thousands of rows for a long run, and a single bad one must
    never silently drop the rest."""
    if not diagnostics:
        return 0
    rows = [
        tuple(_clean_val(run_id if c == "run_id" else d.get(c)) for c in ["run_id"] + _BACKTEST_DIAG_COLS)
        for d in diagnostics
    ]
    cols = ["run_id"] + _BACKTEST_DIAG_COLS
    import logging
    log = logging.getLogger("pyquant.state")
    inserted = 0
    try:
        if _using_postgres():
            placeholders = ",".join(["%s"] * len(cols))
            sql = f"INSERT INTO pyquant_backtest_diagnostics ({','.join(cols)}) VALUES ({placeholders})"
            with _pg_conn().cursor() as cur:
                for row in rows:
                    try:
                        cur.execute(sql, row)
                        inserted += 1
                    except Exception as e:
                        log.error(f"record_backtest_diagnostics: skipped one row for run {run_id}: {e}")
        else:
            placeholders = ",".join(["?"] * len(cols))
            sql = f"INSERT INTO pyquant_backtest_diagnostics ({','.join(cols)}) VALUES ({placeholders})"
            with _lock, _sqlite_conn() as conn:
                for row in rows:
                    try:
                        conn.execute(sql, row)
                        inserted += 1
                    except Exception as e:
                        log.error(f"record_backtest_diagnostics: skipped one row for run {run_id}: {e}")
    except Exception as e:
        log.error(f"record_backtest_diagnostics: failed for run {run_id}: {e}")
    return inserted


def get_backtest_diagnostics(run_id: int, symbol: Optional[str] = None) -> list[dict]:
    """Returns every persisted gate-diagnostic row for one backtest run,
    oldest first, optionally filtered to one symbol. Powers the Compare
    page's / RunDetailModal's backtest-vs-live gate comparison."""
    cols = ["id", "run_id"] + _BACKTEST_DIAG_COLS
    where, params = " WHERE run_id = " + ("%s" if _using_postgres() else "?"), [run_id]
    if symbol:
        where += " AND symbol = " + ("%s" if _using_postgres() else "?")
        params.append(symbol)
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    f"SELECT {','.join(cols)} FROM pyquant_backtest_diagnostics{where} ORDER BY ts ASC",
                    params,
                )
                return [_row_timestamps_to_iso(dict(zip(cols, row)), ("ts", "train_window_start", "train_window_end")) for row in cur.fetchall()]
        with _lock, _sqlite_conn() as conn:
            rows = conn.execute(
                f"SELECT {','.join(cols)} FROM pyquant_backtest_diagnostics{where} ORDER BY ts ASC",
                params,
            ).fetchall()
            return [_row_timestamps_to_iso(dict(zip(cols, row)), ("ts", "train_window_start", "train_window_end")) for row in rows]
    except Exception:
        return []


def get_backtest_diagnostic_at(run_id: int, symbol: str, ts: str, window_seconds: int = 5400) -> Optional[dict]:
    """Returns the backtest diagnostic row for one run + symbol that
    falls in the SAME calendar hour (UTC) as `ts`.

    2026-11-03: tightened from a plain ±90-minute nearest-match to an
    exact same-hour match. Both sides of this comparison are
    fundamentally hourly — walkforward.py's bars and live's
    hourly_task() (itself run-guarded to at most once per hour) both
    key off an hour boundary — so "nearest within 90 minutes" was
    needlessly loose and could pair a backtest bar with a DIFFERENT
    live hour's reading. That's exactly how a real trend-disagreement
    in the UI (backtest UP, live DOWN for "the same" timestamp) could
    actually just be a matching bug instead of a genuine model
    divergence. `window_seconds` is now only a tiebreak distance cap
    used if more than one row lands in the same hour (e.g. from a
    run-guard incident producing duplicate hourly rows), not the
    primary match criterion."""
    rows = get_backtest_diagnostics(run_id, symbol=symbol)
    if not rows or not ts:
        return None
    try:
        target = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
    except Exception:
        return None
    target_u = target.astimezone(timezone.utc)
    target_bucket = (target_u.year, target_u.month, target_u.day, target_u.hour)
    best, best_delta = None, None
    for r in rows:
        try:
            rt = datetime.fromisoformat(str(r["ts"]).replace("Z", "+00:00"))
            if rt.tzinfo is None:
                rt = rt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
        rt_u = rt.astimezone(timezone.utc)
        if (rt_u.year, rt_u.month, rt_u.day, rt_u.hour) != target_bucket:
            continue
        delta = abs((rt_u - target_u).total_seconds())
        if delta <= window_seconds and (best_delta is None or delta < best_delta):
            best, best_delta = r, delta
    return best


_DIAG_HISTORY_COLS = [
    "symbol", "stage_reached", "signal_fired", "trend", "price", "pred",
    "pct_diff", "vol", "vol_gate_threshold", "vol_gate_passed",
    "strict_diff", "strict_threshold", "strict_gate_passed", "error",
    # 2026-11-06 — see the matching CREATE TABLE/ALTER comment for why
    # these were added (expanded live-vs-backtest comparison).
    "high_pred", "low_pred", "buy_price", "sell_price",
    "train_window_start", "train_window_end", "train_bar_count",
    # 2026-11-12 — see the matching CREATE TABLE/ALTER comment for why
    # these were added (UKF-drift investigation: internal filter state).
    "ukf_velocity", "ukf_p_price_var", "ukf_p_velocity_var",
    # 2026-11-12, second pass — see the matching CREATE TABLE/ALTER
    # comment: raw measurement actually fed into .update() each tick.
    "raw_close", "raw_high", "raw_low", "raw_bar_ts",
    # 2026-11-13 — see the matching CREATE TABLE/ALTER comment: from-
    # scratch fresh-trained UKF predict values + which source drove the
    # tick's actual signal (bypass-persisted-state workaround).
    "fresh_pred", "fresh_high_pred", "fresh_low_pred", "signal_source_pred",
]


def record_diagnostic_history(symbol: str, diag: dict, source: str = "p4_search") -> None:
    """Appends one Signal Diagnostics row (2026-10-31) — see this
    module's pyquant_diagnostics_history CREATE TABLE comment for why
    this exists alongside (not instead of) the single-latest-snapshot
    pyquant_kv blob pyq_p4.py also still writes. Best-effort/non-fatal,
    like every write this module makes from the trading engine's own
    path — never raises into the caller.

    2026-11-03 (shadow signal comparison): `source` tags which
    optimizer's parameters this diagnostic was evaluated against —
    'p4_search' (default; today's actual live-trading optimizer) or
    'walkforward' (the shadow comparison optimizer, run read-only
    alongside it — see pyq_p4.py's hourly_task() and PLAN.md's
    2026-11-03 "shadow signal comparison" entry). hourly_task() now
    calls this once per source per tick instead of once total."""
    try:
        cols = _DIAG_HISTORY_COLS + ["source"]
        row = tuple(diag.get(c) for c in _DIAG_HISTORY_COLS) + (source,)
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    f"INSERT INTO pyquant_diagnostics_history ({','.join(cols)}, ts) "
                    f"VALUES ({','.join(['%s'] * len(cols))}, now())",
                    row,
                )
            return
        with _lock, _sqlite_conn() as conn:
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                f"INSERT INTO pyquant_diagnostics_history ({','.join(cols)}, ts) "
                f"VALUES ({','.join(['?'] * len(cols))}, ?)",
                row + (now,),
            )
    except Exception:
        pass  # diagnostics logging is best-effort, never lets a trading tick fail


def list_diagnostic_history(symbol: Optional[str] = None, limit: int = 300, source: Optional[str] = None) -> list[dict]:
    """Returns recent Signal Diagnostics history rows, newest first,
    optionally filtered to one symbol and/or one `source` ('p4_search'
    or 'walkforward' — see record_diagnostic_history()). Powers the
    Live Monitor page's history chart/table (2026-10-31)."""
    cols = ["id", "symbol", "ts"] + _DIAG_HISTORY_COLS[1:] + ["source"]
    clauses, params = [], []
    if symbol:
        clauses.append("symbol = %s" if _using_postgres() else "symbol = ?")
        params.append(symbol)
    if source:
        clauses.append("source = %s" if _using_postgres() else "source = ?")
        params.append(source)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    f"SELECT {','.join(cols)} FROM pyquant_diagnostics_history{where} "
                    f"ORDER BY id DESC LIMIT %s", (*params, limit),
                )
                return [_row_timestamps_to_iso(dict(zip(cols, row)), ("ts", "train_window_start", "train_window_end")) for row in cur.fetchall()]
        with _lock, _sqlite_conn() as conn:
            rows = conn.execute(
                f"SELECT {','.join(cols)} FROM pyquant_diagnostics_history{where} "
                f"ORDER BY id DESC LIMIT ?", (*params, limit),
            ).fetchall()
            return [_row_timestamps_to_iso(dict(zip(cols, row)), ("ts", "train_window_start", "train_window_end")) for row in rows]
    except Exception:
        return []


def list_runs(run_type: Optional[str] = None, limit: int = 50) -> list[dict]:
    """Returns recent runs with automatic stale-job cleanup."""
    _reap_stale_runs()
    clause, params = "", []
    if run_type:
        clause = " WHERE run_type = %s" if _using_postgres() else " WHERE run_type = ?"
        params.append(run_type)
    cols = ", ".join(_RUN_COLUMNS)
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    f"SELECT {cols} FROM pyquant_runs{clause} ORDER BY id DESC LIMIT %s", (*params, limit),
                )
                return [_row_to_run(row) for row in cur.fetchall()]
        with _lock, _sqlite_conn() as conn:
            rows = conn.execute(
                f"SELECT {cols} FROM pyquant_runs{clause} ORDER BY id DESC LIMIT ?", (*params, limit),
            ).fetchall()
            return [_row_to_run(row) for row in rows]
    except Exception:
        return []


# ── Kaggle backtest integration (Section 6.1 of CLAUDE.md) ──────────────────
#
# A UI-submitted backtest request doesn't run synchronously inside the
# Vercel API (see CLAUDE.md/KAGGLE.md for why — Vercel has neither the
# compute time nor a durable filesystem for this). Instead, the API calls
# Kaggle's API directly to launch a kernel with the chosen params, writes
# an immediate "queued" row here so the UI has something to show right
# away, and the Kaggle notebook itself calls update_run_status() (via a
# small HTTP call back to a new API endpoint, or directly against this
# same DATABASE_URL — see KAGGLE.md for which) as it moves from queued to
# running to completed/failed, with the real metrics attached at the end.

def request_backtest(run_type: str, params: dict, kaggle_ref: Optional[str] = None,
                      symbol: Optional[str] = None) -> Optional[int]:
    """Writes a new 'queued' row for a UI-submitted backtest/optimizer
    request. Returns the new row's id (the UI polls get_run(id) for
    status), or None on failure."""
    now = datetime.now(timezone.utc).isoformat()
    params_json = json.dumps(params, default=str) if params is not None else None
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(
                    "INSERT INTO pyquant_runs (run_type, symbol, params, metrics, started_at, finished_at, status, kaggle_ref) "
                    "VALUES (%s,%s,%s,%s,now(),now(),'queued',%s) RETURNING id",
                    (run_type, symbol, params_json, "{}", kaggle_ref),
                )
                return cur.fetchone()[0]
        with _lock, _sqlite_conn() as conn:
            cur = conn.execute(
                "INSERT INTO pyquant_runs (run_type, symbol, params, metrics, started_at, finished_at, status, kaggle_ref) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (run_type, symbol, params_json, "{}", now, now, "queued", kaggle_ref),
            )
            return cur.lastrowid
    except Exception:
        # Best-effort, matching this module's other writers — logged by
        # the caller (the API layer), which has a logger; this module
        # intentionally has none.
        return None


def update_run_status(run_id: int, status: str, metrics: Optional[dict] = None,
                       kaggle_ref: Optional[str] = None, error: Optional[str] = None) -> bool:
    """Moves a queued/running row forward (status='running'|'completed'|
    'failed'). When metrics is given, also overwrites metrics. Bumps
    finished_at to now() on every terminal transition (status in
    'completed'/'failed'), not just when metrics is given — call this on
    the terminal transition, not on the queued->running one.

    2026-11-02: previously finished_at only got bumped when metrics was
    passed, which every *failure* call site (run_backtest.py,
    run_backtest_gha.py, p4_orchestra.py, api/index.py's GitHub-dispatch/
    Kaggle-push error paths) does NOT do — they call
    update_run_status(run_id, "failed", error=...) with no metrics. That
    left finished_at stuck at its request_backtest()-time "queued"
    timestamp for every failed run, so the Backtest Window & Runtime
    panel's "Finished" column (and anything else reading finished_at) showed
    queue time, not actual failure time, and a run that failed quickly
    could look like it ran for ages (or vice versa). Keying the bump off
    `status` instead of `metrics is not None` fixes every call site at
    once without touching each one individually.

    Best-effort: never raises, returns False on failure so a caller (the
    Kaggle notebook, or a status-check endpoint) can log and move on
    rather than crash."""
    try:
        sets, vals = ["status = " + ("%s" if _using_postgres() else "?")], [status]
        if metrics is not None:
            sets.append("metrics = " + ("%s" if _using_postgres() else "?"))
            vals.append(json.dumps(metrics, default=str))
        if status in ("completed", "failed"):
            sets.append("finished_at = now()" if _using_postgres() else "finished_at = ?")
            if not _using_postgres():
                vals.append(datetime.now(timezone.utc).isoformat())
        if kaggle_ref is not None:
            sets.append("kaggle_ref = " + ("%s" if _using_postgres() else "?"))
            vals.append(kaggle_ref)
        if error is not None:
            sets.append("error = " + ("%s" if _using_postgres() else "?"))
            vals.append(error)
        vals.append(run_id)
        set_clause = ", ".join(sets)
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(f"UPDATE pyquant_runs SET {set_clause} WHERE id = %s", vals)
        else:
            with _lock, _sqlite_conn() as conn:
                conn.execute(f"UPDATE pyquant_runs SET {set_clause} WHERE id = ?", vals)
        return True
    except Exception:
        # Best-effort — logged by the caller, same convention as above.
        return False


# ── Trading on/off switch (Phase 2 — UI's LIVE/PAPER/OFF control) ───────────
#
# Scope note: LIVE vs PAPER is which Binance credentials/host the process
# connects to (testnet.binancefuture.com vs mainnet) — that connection is
# built once at process start (see p4_utils.py's _create_binance_client()),
# so switching it still requires restarting the orchestra process with
# PYQUANT_MODE set accordingly; the procurement/integration guide covers
# that restart step. OFF, by contrast, is made a genuinely live control
# here: it does NOT touch PYQUANT_MODE/credentials, and does NOT stop
# PositionGuard from continuing to manage any ALREADY-OPEN position's
# bracket orders (that would be unsafe — an open position must keep its
# protective SL/TP). It only gates placing NEW entry orders, checked by
# pyq_p4.py's hourly_task() at the top of every cycle, so a toggle here
# takes effect on the next scheduled run without a restart.

_TRADING_ENABLED_KEY = "trading_enabled"


def is_trading_enabled() -> bool:
    """True (the default) unless the UI has explicitly set OFF."""
    val = get_json(_TRADING_ENABLED_KEY, default={"enabled": True})
    return bool(val.get("enabled", True)) if isinstance(val, dict) else True


def set_trading_enabled(enabled: bool) -> None:
    set_json(_TRADING_ENABLED_KEY, {"enabled": bool(enabled)})


# ── Signals baseline ("fresh start") ─────────────────────────────────────
#
# 2026-10-26: the owner asked for a way to have the Dashboard/aggregate
# stats "start fresh" after the TP/SL close-tracking fix (PLAN.md's
# 2026-10-25 entry) closed a backlog of old signals whose PnL numbers
# predate that fix — without deleting any history, since it's still
# needed for the Backtest-vs-Live comparison page (compute_live_performance()
# below) and the Signals page's full record. This is a soft marker, not
# a data reset: everything before `reset_at` simply stops counting toward
# "recent"/aggregate figures; it's still there if you query for it
# directly (e.g. the Signals page's full history, or a future "all time"
# toggle).

_SIGNALS_BASELINE_KEY = "pyquant_signals_baseline"


def get_signals_baseline() -> Optional[str]:
    """Returns the ISO timestamp signals/stats should be considered
    "fresh" from, or None if the baseline has been explicitly cleared
    (Settings page's "Clear" button — means: count everything).

    2026-10-27 self-heal: if the `pyquant_kv` row has NEVER been written
    at all (the common case — most deployments never click "Start Fresh
    From Now"), this auto-initializes it to now() the first time it's
    read, instead of defaulting to "count everything". Found because a
    pre-2026-10-25 $6 USD-PnL leftover signal kept showing up in the
    Dashboard's "recent" figures even after later live fixes — the owner
    had to opt in by hand, which they reasonably didn't realize was
    needed. An EXPLICIT clear (which stores `{"reset_at": None}`, a
    present-but-null row — distinct from an absent row) still means
    "count everything" and is never overridden here."""
    val = get_json(_SIGNALS_BASELINE_KEY)
    if val is None:
        return set_signals_baseline()
    return val.get("reset_at") if isinstance(val, dict) else None


def set_signals_baseline(reset_at: Optional[str] = None) -> str:
    """Sets (or re-sets) the baseline to `reset_at`, or now() if omitted.
    Returns the timestamp actually stored."""
    ts = reset_at or datetime.now(timezone.utc).isoformat()
    set_json(_SIGNALS_BASELINE_KEY, {"reset_at": ts})
    return ts


def clear_signals_baseline() -> None:
    """Reverts to "count everything" (no baseline)."""
    set_json(_SIGNALS_BASELINE_KEY, {"reset_at": None})


def compute_live_performance(since: Optional[str] = None, limit: int = 500) -> dict:
    """Aggregate win-rate / avg leveraged-%-return / trade-count summary
    over closed signals, optionally restricted to those opened at or
    after `since` (an ISO timestamp — pass get_signals_baseline()'s
    value to respect the "fresh start" marker). Shared by GET
    /api/dashboard (recent figures) and GET /api/compare (the
    Backtest-vs-Live comparison page, PLAN.md's 2026-10-26 entry) so the
    two screens can't quietly compute this two different ways."""
    rows = list_signals(limit=limit)
    # "Ghosted" rows (log_signal()'s overlapping-signal flag, 2026-10-31)
    # are excluded here on purpose — the prior open trade's equity was
    # still committed when this one opened, so it isn't independently-
    # at-risk capital and shouldn't move the average return. It's still
    # a real row (visible via list_signals() on the Signals page); only
    # the aggregate performance math skips it.
    #
    # 2026-12-05: matches real terminal outcomes only (status startswith
    # "closed_") rather than "anything but None/open" — a 'pending_fill'
    # (Limit order not yet confirmed filled) or 'expired_unfilled' (never
    # filled, cancelled) row never actually traded, so including either
    # here would inflate trade_count/dilute win_rate_pct with rows that
    # have no real realized_pnl_pct behind them. See log_signal()'s
    # order_type docstring for the incident this fixed.
    closed = [r for r in rows if (r.get("status") or "").startswith("closed_") and not r.get("is_ghosted")]
    if since:
        try:
            since_dt = datetime.fromisoformat(since)
            closed = [
                r for r in closed
                if r.get("opened_at") and datetime.fromisoformat(r["opened_at"]) >= since_dt
            ]
        except Exception:
            pass  # a malformed baseline timestamp degrades to "count everything", not a crash

    pct_vals = [r["realized_pnl_pct"] for r in closed if r.get("realized_pnl_pct") is not None]
    wins = [r for r in closed if r.get("status") == "closed_tp"]
    losses = [r for r in closed if r.get("status") == "closed_sl"]
    return {
        "since": since,
        "trade_count": len(closed),
        "win_count": len(wins),
        "loss_count": len(losses),
        "win_rate_pct": (len(wins) / len(closed) * 100.0) if closed else None,
        "avg_pnl_pct": (sum(pct_vals) / len(pct_vals)) if pct_vals else None,
        # 2026-11-14 — added for the Dashboard's windowed "Returns (%)"
        # card, which the owner pointed out should show the CUMULATIVE
        # return across the selected window (the simple sum of each
        # trade's own leveraged %% return — not compounded capital,
        # since each trade risks a fresh entry_capital slice, not the
        # account's whole growing balance), not an average that hides
        # how many trades actually contributed. avg_pnl_pct is left as
        # it was (GET /api/dashboard's "Avg. Return (recent)" tile and
        # GET /api/compare both already read it; this is additive only).
        "cumulative_pnl_pct": sum(pct_vals) if pct_vals else None,
        # 2026-11-25 — added alongside cumulative_pnl_pct (additive) for
        # the Dashboard's new COMP toggle: geometric/compounded return,
        # i.e. what the account would show if each trade's % return
        # applied to the then-current balance rather than a flat/reset
        # stake (prod(1+r) - 1). See the 2026-11-23 audit doc's Finding 3
        # for why these two numbers are NOT the same thing and both are
        # worth keeping — additive is what SIGNAL_ONLY_MODE's flat
        # placeholder balance actually did; compounded is what the same
        # sequence of returns would do under real wallet-balance sizing.
        "compounded_pnl_pct": (
            (math.prod(1.0 + p for p in pct_vals) - 1.0) if pct_vals else None
        ),
        "pct_sample_size": len(pct_vals),
    }


def compute_comparison_buckets(run_id: Optional[int] = None, since: Optional[str] = None,
                                limit: int = 1000) -> dict:
    """Day-bucketed Backtest-vs-Live comparison data — the matching
    strategy compare.html's "brainstorm" section settled on (2026-10-26):
    not a 1:1 trade match (live ticks every ~5 minutes against real-time
    bars while a backtest walks fixed historical windows, so timestamps
    never line up exactly), but bucketing both sides by UTC calendar day
    and comparing trade count / win rate / avg return per day — tolerant
    of the timing skew while far more granular than one whole-history
    number each. Built 2026-10-29 directly on the per-trade persistence
    (`pyquant_backtest_trades`) added 2026-10-28.

    `run_id`: which backtest run's trades to bucket; None (default) uses
    the latest *completed* walkforward run. `since`: the same "fresh
    start" signals baseline GET /api/dashboard and GET /api/compare
    already respect, applied to the live side only — a backtest run has
    no such concept; it's always its own fixed historical window.

    Returns {"run_id": ..., "live_by_day": {date: {...}}, "backtest_by_day": {date: {...}}}
    — one entry per UTC calendar day (YYYY-MM-DD) with at least one
    trade on that side. Best-effort/non-fatal: empty buckets on any
    failure rather than raising, matching this module's standing
    try/except convention for every read used by the UI."""
    # Updated snippet inside pyquant_state.py -> compute_comparison_buckets()
    def _bucket(rows: list, date_key: str, pct_key: str, win_pred, exit_price_key: str = "exit_price") -> dict:
        """`exit_price_key` (2026-11-13 fix): live rows (from list_signals())
        store their close price under `outcome_price`, not `exit_price` —
        `pyquant_backtest_trades` rows are the only ones with a real
        `exit_price` column. This function previously always read
        `exit_price` regardless of which rows were passed in, so every
        LIVE trade's "Exit" came back None even once the trade had
        actually closed (a real outcome_price existed, just under a
        different key) — this is why the Compare page's live trade rows
        always showed "—" for Exit. Backtest rows are unaffected (their
        real column genuinely is `exit_price`, the default)."""
        buckets: dict = {}
        for r in rows:
            ts = r.get(date_key)
            if not ts:
                continue
            day = str(ts)[:10]
            if len(day) != 10:
                continue
            b = buckets.setdefault(day, {"trade_count": 0, "wins": 0, "pct_vals": [], "trades": []})
            b["trade_count"] += 1
            if win_pred(r):
                b["wins"] += 1
            pv = r.get(pct_key)
            if pv is not None:
                b["pct_vals"].append(pv)
            # Store individual trade record for drill-down view
            b["trades"].append({
                "id": r.get("id"),
                "symbol": r.get("symbol"),
                "side": r.get("side"),
                "entry_price": r.get("entry_price"),
                "exit_price": r.get(exit_price_key),
                "pnl_pct": pv,
                "status": r.get("status"),
                "exit_leg": r.get("exit_leg"),
                "entry_ts": r.get("entry_ts") or r.get("opened_at"),
                "exit_ts": r.get("exit_ts") or r.get("closed_at"),
            })
        out = {}
        for day, b in buckets.items():
            out[day] = {
                "trade_count": b["trade_count"],
                "win_rate_pct": (b["wins"] / b["trade_count"] * 100.0) if b["trade_count"] else None,
                "avg_pnl_pct": (sum(b["pct_vals"]) / len(b["pct_vals"])) if b["pct_vals"] else None,
                # 2026-11-25 — added alongside avg_pnl_pct for the Compare
                # page's Day-by-Day table: comparing two days (or live vs
                # backtest for a day) by AVERAGE per-trade return hides
                # trade-count differences entirely — a day with 1 trade at
                # +20% and a day with 10 trades averaging +2% each show as
                # "better"/"worse" by the wrong measure for a day-over-day
                # comparison. This is the day's additive (sum, not
                # geometric) cumulative return — same convention as
                # compute_live_performance()'s cumulative_pnl_pct — which
                # is what actually answers "how did this day do." avg_pnl_pct
                # is left in place for any other caller that still wants a
                # per-trade average.
                "daily_return_pct": sum(b["pct_vals"]) if b["pct_vals"] else None,
                "trades": b["trades"],
            }
        return out

    try:
        if run_id is None:
            wf_runs = list_runs(run_type="walkforward", limit=1)
            wf = wf_runs[0] if wf_runs and wf_runs[0].get("status") == "completed" else None
            run_id = wf["id"] if wf else None

        backtest_trades = get_backtest_trades(run_id) if run_id is not None else []
        backtest_by_day = _bucket(
            backtest_trades, "exit_ts", "pnl_pct",
            lambda t: (t.get("pnl_pct") or 0) > 0,
        )

        live_rows = list_signals(limit=limit)
        # Ghosted rows excluded here too — see compute_live_performance()'s
        # matching comment; a comparison against the backtest shouldn't be
        # skewed by overlapping-signal rows that never represented
        # independent capital. 2026-12-05: "closed_" prefix match, not
        # "anything but open" — see compute_live_performance()'s matching
        # comment (pending_fill/expired_unfilled never actually traded).
        live_closed = [r for r in live_rows if (r.get("status") or "").startswith("closed_") and not r.get("is_ghosted")]
        if since:
            try:
                since_dt = datetime.fromisoformat(since)
                live_closed = [
                    r for r in live_closed
                    if r.get("opened_at") and datetime.fromisoformat(r["opened_at"]) >= since_dt
                ]
            except Exception:
                pass  # malformed baseline degrades to "count everything", not a crash
        live_by_day = _bucket(
            live_closed, "closed_at", "realized_pnl_pct",
            lambda r: r.get("status") == "closed_tp",
            exit_price_key="outcome_price",
        )

        # 2026-11-13 — tick-aligned side-by-side rows (owner's explicit
        # ask: "if live only generated one signal, it would be on the
        # same row as the backtest's signal of that tick" rather than
        # two independent lists the reader has to cross-reference by
        # eye). Both sides' entry_ts are genuinely hourly (live's
        # hourly_task() is run-guarded to at most once/hour; backtest's
        # bars are hourly too), so grouping by the UTC hour of
        # entry_ts is a real, meaningful alignment key here — not a
        # loose approximation. One row per hour that EITHER side has a
        # trade in; a side with nothing that hour renders as empty
        # rather than being hidden, so a "live generated nothing here"
        # hour is itself visible instead of silently dropped.
        def _hour_key(ts):
            if not ts:
                return None
            s = str(ts)
            return s[:13] if len(s) >= 13 else None

        def _align_by_hour(live_trades: list, backtest_trades: list) -> list:
            # FIXED 2026-11-14: this used to assign a single dict slot
            # ("live"/"backtest") per hour-bucket, so a second trade on
            # the same side landing in the same UTC hour silently
            # overwrote the first — confirmed real data loss (backtest
            # 2026-11-14 had 5 trades; the aligned view only showed 3
            # before this fix, because two BTC trades collided with
            # other trades in the same hour bucket). Both sides are now
            # lists, accumulated via append rather than assignment, so
            # multiple same-hour trades on one side all survive.
            rows: dict = {}
            for t in live_trades:
                hk = _hour_key(t.get("entry_ts"))
                if hk is None:
                    continue
                rows.setdefault(hk, {"hour": hk, "live": [], "backtest": []})["live"].append(t)
            for t in backtest_trades:
                hk = _hour_key(t.get("entry_ts"))
                if hk is None:
                    continue
                rows.setdefault(hk, {"hour": hk, "live": [], "backtest": []})["backtest"].append(t)
            return sorted(rows.values(), key=lambda r: r["hour"])

        aligned_by_day = {}
        for day in set(live_by_day) | set(backtest_by_day):
            aligned_by_day[day] = _align_by_hour(
                live_by_day.get(day, {}).get("trades", []),
                backtest_by_day.get(day, {}).get("trades", []),
            )

        return {
            "run_id": run_id, "live_by_day": live_by_day, "backtest_by_day": backtest_by_day,
            "aligned_by_day": aligned_by_day,
        }
    except Exception:
        return {"run_id": run_id, "live_by_day": {}, "backtest_by_day": {}, "aligned_by_day": {}}


def get_run(run_id: int) -> Optional[dict]:
    """Returns a single run by id, or None if not found/on error."""
    cols = ", ".join(_RUN_COLUMNS)
    try:
        if _using_postgres():
            with _pg_conn().cursor() as cur:
                cur.execute(f"SELECT {cols} FROM pyquant_runs WHERE id = %s", (run_id,))
                row = cur.fetchone()
                return _row_to_run(row) if row else None
        with _lock, _sqlite_conn() as conn:
            row = conn.execute(f"SELECT {cols} FROM pyquant_runs WHERE id = ?", (run_id,)).fetchone()
            return _row_to_run(row) if row else None
    except Exception:
        return None
