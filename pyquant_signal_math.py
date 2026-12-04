"""
pyquant_signal_math.py

Shared signal / stop-loss / take-profit / profit-target math for
pyq_p4.py, p4_utils.py and walkforward.py.

Added as part of the "Phase 0 — port walkforward's validated logic into
live" unification pass (see the PyQuant Stabilization Sprint plan doc).
walkforward.py is the project's trusted, validated reference
implementation; the constants and formulas below are extracted here so
live and walkforward can no longer drift apart from each other by
accident — a change to a shared value now has to be made once, in one
place, and is immediately visible to both.

These values reflect walkforward.py's "v4 Production Edition" validated
baseline (a 15-day walk-forward run: +276.95% return, 86.7% win rate,
Sharpe 16.73), itself the product of substantially more historical
walkforward/backtest tuning than that one run alone — NOT a single
experiment. Do not "fix" these by re-deriving them from first principles;
change walkforward.py first, confirm there, then port the change here.
"""
from __future__ import annotations

from typing import Optional

# ── Leverage ────────────────────────────────────────────────────────────────
# 10x, confirmed by extensive walkforward/backtest tuning (not an
# arbitrary live-only choice).
LEVERAGE_DEFAULT = 10

# ── ATR-adaptive stop-loss ───────────────────────────────────────────────────
# Per-symbol fixed-dollar SL delta, used when ATR is unavailable, and the
# floor beneath which the ATR-adaptive delta is never allowed to shrink.
# $225 BTC ( = 7.5 * 30 ) / $16 ETH ( = 16.0 * 1 ) fixed deltas;
# $20 BTC / $8 ETH ATR floors — exactly walkforward.py's BTC_SL_DELTA /
# ETH_SL_DELTA / BTC_SL_FLOOR / ETH_SL_FLOOR.
SL_FIXED_DELTA = {"BTC": 7.5 * 30, "ETH": 16.0 * 1}
SL_FLOOR = {"BTC": 20.0, "ETH": 8.0}
DEFAULT_ATR_MULTIPLIER = 1.8

# ── Max leveraged SL loss cap (2026-12-03, made opt-in 2026-12-05) ──────────
# Both SL_FIXED_DELTA and the ATR-adaptive delta above are PRICE-UNIT
# (dollar) distances, not percentages — so the same delta represents a
# wildly different leveraged loss % depending on where price currently sits.
# This was flagged as a risk in the 2026-11-23 audit (BTC trade #20 at
# $80,813 lost -8.77% on SL; an identical $ delta at $62,049 lost -34.80%)
# and had gotten materially worse as BTC/ETH prices fell: real closed
# trades on 2026-12-03 (ids 92/93/97) hit -41.6%/-42.8%/-52.0% on SL with
# the SAME fixed/ATR deltas that produced single-digit-to-teens % losses
# just weeks earlier at higher prices — confirmed from live signal history,
# not a hypothesis.
#
# 2026-12-03: shipped as an UNCONDITIONAL ceiling (BTC 17.5% / ETH 25%,
# the owner's own previously-proposed values) applied automatically
# whenever entry_price was passed, reasoning that a ceiling can only ever
# shrink an already-planned SL distance, never enlarge one, so it "can't
# introduce a new kind of loss, only cap existing ones."
#
# 2026-12-05 — REVERTED to opt-in, per explicit owner feedback: the new
# Drawdown column on the Signals page (which shows this same SL-distance×
# leverage figure for EVERY signal, not just SL-hit ones) revealed that a
# large fraction of WINNING (closed_tp) trades also had wide SL distances
# at entry — i.e. they were set up with room to breathe before reversing
# to take-profit. A forced tight ceiling has no way to distinguish "this
# wide stop is about to blow out" from "this wide stop is about to become
# a winner" at entry time (no true MAE/intra-trade-excursion tracking
# exists anywhere in the system, live or backtest), so clamping it
# unconditionally risks converting a meaningful share of historical wins
# into forced-smaller-stop losses — exactly the "reduce the winrate
# drastically" risk the owner flagged, and NOT something the "ceiling can
# only shrink, never enlarge" reasoning above actually ruled out (that
# reasoning only shows the cap can't make a single trade's SL-hit loss
# WORSE than the uncapped version — it says nothing about whether
# tightening the stop changes whether SL or TP gets hit first).
#
# Quantified from the full closed-signal history (ids 3-102, 2026-12-05):
#   BTC closed_tp (n=34): median 14.7%, mean 22.2%, p75 31.5%, p90 48.4%, max 52.1%
#   BTC closed_sl (n=6):  median 22.7%, mean 25.8%, p75 38.9%, p90 45.5%, max 50.8%
#   ETH closed_tp (n=50): median 16.8%, mean 20.9%, p75 28.3%, p90 39.3%, max 45.3%
#   ETH closed_sl (n=8):  median 12.2%, mean 16.3%, p75 15.9%, p90 24.8%, max 41.5%
# At the original 17.5%/25% values, 15/34 BTC winners and 17/50 ETH
# winners (≈30-35%) had a wider-than-cap SL distance at entry — i.e. the
# cap would have touched roughly a third of all winning trades, for
# exactly zero certainty any of them would have survived with a tighter
# stop. The closed_sl and closed_tp distributions overlap heavily at
# every symbol (TP medians are actually BELOW the SL medians for BTC),
# so no cap level cleanly separates "about to lose" from "about to win"
# using SL-distance-at-entry alone — this is a real tradeoff, not a free
# lunch, and the right value is a judgment call for the owner, not
# something this ceiling should impose automatically.
#
# So: the cap is now OFF by default (None below == disabled, exact
# pre-2026-12-03 behavior) and only applies when the caller explicitly
# passes a `max_leveraged_pct` dict to sl_delta() (see its docstring) —
# wired in live via a new `sl_max_leveraged_pct` kv setting, manually
# configurable from Settings (GET/POST /api/sl-cap), defaulting to unset.
# If/when the owner does want to turn it on, the data above suggests
# starting well above the original 17.5/25% values to only trim the
# genuine tail rather than the broad TP/SL overlap zone — e.g. BTC ~40-45%
# / ETH ~40-45% clips just the worst SL blowouts (ids 97/92, and ETH's
# id93 at 42.8%) while touching only 4-6 BTC winners and 1-5 ETH winners
# (vs. 15/17 at the original values); BTC ~45% specifically clips only
# id97 (52.0%) among SL losses and only 4 winners (all >50%, essentially
# identical to id97's own distance) — see PLAN.md's 2026-12-05 entry for
# the full per-threshold table this was derived from.
SL_MAX_LEVERAGED_PCT = {"BTC": 0.175, "ETH": 0.25}

# ── Profit-target early exit ─────────────────────────────────────────────────
# Fraction of margin-at-risk (the capital actually allocated to a trade,
# i.e. (position_size * entry_price) / leverage) at which a position is
# closed early via MARKET even though neither TP nor SL has been hit yet.
# Ported directly from walkforward.py's validated run.
PROFIT_TARGET_FRACTION = {"BTC": 0.225, "ETH": 0.175}


# ── Fees / slippage / funding ────────────────────────────────────────────────
# Added 2026-11-25 — ported EXACTLY from walkforward.py's own module-level
# constants (MAKER_FEE/TAKER_FEE/ENTRY_SLIPPAGE_PCT/TP_EXIT_SLIPPAGE_PCT/
# SL_EXIT_SLIPPAGE_PCT/FUNDING_RATE_PER_8H), per a full live-vs-backtest
# structural audit that found live's SIGNAL_ONLY_MODE close-check applied
# NONE of this friction — every simulated fill was completely frictionless,
# which structurally overstated live's realized returns relative to what
# walkforward's own validated backtest reports for an identical signal.
# walkforward.py's own constants are left untouched (it stays the trusted
# reference, zero behavior change there) — these are the same numbers,
# finally available for live to use too.
MAKER_FEE            = 0.0002
TAKER_FEE            = 0.0005
ENTRY_SLIPPAGE_PCT    = 0.0003
TP_EXIT_SLIPPAGE_PCT  = 0.0004
SL_EXIT_SLIPPAGE_PCT  = 0.0008
FUNDING_RATE_PER_8H   = 0.0001


def funding_cost(opened_at, closed_at, qty: float, entry_price: float) -> float:
    """Funding accrued over the position's hold time, charged once per
    completed 8-hour period — matches walkforward.py's funding_cost()
    exactly (same formula, same constant). Accepts ISO strings or
    datetimes for opened_at/closed_at; returns 0.0 on any parse failure
    (best-effort, never blocks a close)."""
    from datetime import datetime as _dt
    try:
        ed = opened_at if hasattr(opened_at, "year") else _dt.fromisoformat(str(opened_at))
        xd = closed_at if hasattr(closed_at, "year") else _dt.fromisoformat(str(closed_at))
        periods = int((xd - ed).total_seconds() // (8 * 3600))
        return max(0, periods) * FUNDING_RATE_PER_8H * qty * entry_price
    except Exception:
        return 0.0


def net_outcome_pct(side: str, entry_price: float, trigger_price: float, leg: str,
                     qty: float, entry_capital: float,
                     opened_at=None, closed_at=None) -> float:
    """Leveraged % return on entry_capital (margin-at-risk), net of exit
    slippage + taker fee + funding — the live counterpart to
    walkforward.py's apply_exit()/market_exit()/funding_cost() chain
    applied to a real trade, so a live SL/TP/profit-target close nets out
    the same kind of friction a real fill would have, instead of the
    frictionless exact-trigger-price fill SIGNAL_ONLY_MODE used before.

    `leg` is "SL", "TP", or "MARKET" (the profit-target early exit,
    which — matching walkforward's market_exit() exactly — gets taker
    fee but NO slippage, since it isn't a resting order at a fixed
    trigger price). Entry slippage/fee is intentionally NOT applied
    here: live's entry_price is already fixed by the time a signal is
    logged (SL/TP are computed relative to it), and re-deriving that
    at close time would retroactively change a number other fields
    already depend on — exit-side friction is where walkforward's own
    numbers are dominated anyway (SL exit slippage is 2.7x entry's)."""
    if entry_price <= 0 or qty <= 0 or entry_capital <= 0:
        return 0.0
    is_buy = side.capitalize() == "Buy"
    if leg == "MARKET":
        filled = trigger_price
    else:
        slip = SL_EXIT_SLIPPAGE_PCT if leg == "SL" else TP_EXIT_SLIPPAGE_PCT
        filled = trigger_price * (1 - slip) if is_buy else trigger_price * (1 + slip)
    pnl_raw = compute_profit(side, entry_price, filled, qty)
    exit_commission = TAKER_FEE * qty * filled
    fc = funding_cost(opened_at, closed_at, qty, entry_price) if opened_at and closed_at else 0.0
    net_pnl = pnl_raw - exit_commission - fc
    return net_pnl / entry_capital


def symbol_key(symbol: str) -> str:
    """Normalizes any of the system's symbol spellings (BTC/USD, BTC, BTCUSDT, ...) to 'BTC' or 'ETH'."""
    s = symbol.upper()
    if "BTC" in s:
        return "BTC"
    if "ETH" in s:
        return "ETH"
    raise ValueError(f"Unknown symbol: {symbol}")


def sl_delta(symbol: str, atr: float = 0.0, atr_mult: Optional[float] = None,
             entry_price: Optional[float] = None, leverage: float = LEVERAGE_DEFAULT,
             max_leveraged_pct: Optional[dict] = None) -> float:
    """
    The stop-loss distance (in price units) from entry for `symbol`.
    ATR-adaptive when `atr` and `atr_mult` are supplied (and atr > 0);
    otherwise the fixed-dollar delta. Matches walkforward.py's
    `sl_price()` delta calculation exactly.

    2026-12-03/05: the returned distance can OPTIONALLY be capped so the
    resulting LEVERAGED loss can never exceed a per-symbol ceiling — but
    as of 2026-12-05 this is opt-in only (see SL_MAX_LEVERAGED_PCT's
    comment above for why it's no longer automatic). Pass
    `max_leveraged_pct` as a {"BTC": pct, "ETH": pct} dict to enable it
    for this call (a symbol missing from the dict, or the dict itself
    being None/empty, means "no cap for that call" — the previous
    unconditional-whenever-entry_price-is-set behavior is gone).
    `entry_price` alone no longer triggers any clamping by itself; it's
    only used to convert `max_leveraged_pct` into a price-unit distance
    when a cap IS supplied.
    """
    key = symbol_key(symbol)
    floor = SL_FLOOR[key]
    if atr and atr > 0 and atr_mult is not None:
        delta = max(atr_mult * atr, floor)
    else:
        delta = SL_FIXED_DELTA[key]
    if max_leveraged_pct and entry_price and entry_price > 0 and leverage > 0:
        cap_pct = max_leveraged_pct.get(key)
        if cap_pct:
            max_delta = entry_price * cap_pct / leverage
            delta = min(delta, max_delta)
    return delta


def compute_profit(side: str, entry: float, exit_price: float, qty: float) -> float:
    """Signed PnL in quote currency. Matches walkforward.py's compute_profit()."""
    return (exit_price - entry) * qty if side.capitalize() == "Buy" else (entry - exit_price) * qty


def outcome_pct(side: str, entry_price: float, exit_price: float,
                 leverage: float = LEVERAGE_DEFAULT) -> float:
    """Signed, LEVERAGED percentage return on the capital allocated to a
    trade — e.g. 0.0183 means "+1.83%" of the margin actually at risk, not
    of the full wallet balance.

    Added 2026-10-25: SIGNAL_ONLY_MODE has no real wallet balance to diff
    a close against (Binance is geo-blocked / never called), so a
    dollar-based realized_pnl is either unavailable or, if computed
    against a stale/placeholder balance figure, meaningless — see
    pyq_p4.py's `_check_signal_only_closes()` docstring for the Oct 25
    "+$3.00 on every SL hit" incident this replaces. A plain price-return
    percentage needs no balance at all, and multiplying by leverage keeps
    it comparable to how a real leveraged account's return would look."""
    if entry_price <= 0:
        return 0.0
    raw = (exit_price - entry_price) / entry_price if side.capitalize() == "Buy" \
        else (entry_price - exit_price) / entry_price
    return raw * leverage


def margin_at_risk(position_size: float, entry_price: float, leverage: float = LEVERAGE_DEFAULT) -> float:
    """The capital actually allocated to a position: (qty * entry) / leverage."""
    if leverage <= 0:
        return 0.0
    return (position_size * entry_price) / leverage


def profit_target_threshold(symbol: str, position_size: float, entry_price: float,
                             leverage: float = LEVERAGE_DEFAULT) -> float:
    """
    The unrealized-PnL level at which `symbol`'s open position should be
    closed early (MARKET), per walkforward's validated profit-target
    rule: margin_at_risk * PROFIT_TARGET_FRACTION[symbol].
    """
    key = symbol_key(symbol)
    return margin_at_risk(position_size, entry_price, leverage) * PROFIT_TARGET_FRACTION[key]


def expected_max_loss(entry_price: float, sl_price: float, allocated_capital: float,
                       leverage: float = LEVERAGE_DEFAULT) -> float:
    """
    The dollar loss expected if SL is hit, calibrated against the capital
    actually allocated to THIS trade — not the full wallet balance at
    signal-generation time (that mismatch was Phase 0's expected_max_loss
    bug: single-signal trades allocate 80% of wallet balance and
    double-signal trades split 50/50, but the original balance-based
    figure didn't know which split would apply yet).
    """
    if entry_price <= 0:
        return 0.0
    pos_est = (allocated_capital * leverage) / entry_price
    return abs(entry_price - sl_price) * pos_est


# ── Optimizer objective — trade-frequency + win-rate aware (2026-11-08) ─────
# Added after the owner's own observation from the live engine's first
# two trades (both winners, ~5% avg): "the thresholds are too strict...
# we're not testing the platform much if no signal is being generated."
# Both walkforward.py's and p4_search.py's _evaluate_params()/objective()
# previously scored a candidate (strict/stricts) purely by total % return
# over the search window — nothing in that objective rewards firing more
# often or penalizes firing too rarely, so a pure-return-maximizing
# search naturally gravitates toward whatever thresholds are strict
# enough to be rare-but-accurate, if that happens to compound to a
# higher total return than trading more often — which is exactly what's
# been observed live. This adds two smooth penalty terms on top of the
# existing pnl_pct objective so the search explicitly favors landing in
# a target trading-frequency band with a minimum win-rate floor, while
# still preferring higher return among candidates that satisfy both.
#
# TARGET_TRADES_PER_DAY_RANGE reflects the owner's own two statements in
# the same message: "about 3-4 trades a day are okay" and, restated more
# aggressively a few lines later, "2-5 times a day" — (2.0, 5.0) covers
# both without contradicting either.
#
# MIN_WIN_RATE_FLOOR is set to 0.70, not the owner's stated "about 75%"
# target — deliberately, to leave margin for backtest-to-live execution
# differences a backtest can't fully capture (slippage, fees, and the
# day-bucketing/partial-bar effects documented in PLAN.md's 2026-11-07/
# 2026-11-08 entries). A search tuned to exactly hit 75% in-backtest has
# no slack left once real execution differs even slightly.
#
# The penalty scale constants below (*_PENALTY_PER_*) are a first pass,
# not empirically validated against real data — this sandbox has no
# network access to Alpaca, so there's no way to run the real optimizer
# here and see where it actually converges. Check the next optimizer
# run's resulting trades_per_day/win_rate (now surfaced in its returned
# dict — see score_candidate()'s docstring) and adjust these scales if
# the search isn't landing in the target band as intended.
TARGET_TRADES_PER_DAY_RANGE = (2.0, 5.0)
MIN_WIN_RATE_FLOOR = 0.70
FREQUENCY_PENALTY_PER_TRADE_PER_DAY = 40.0  # score lost per 1.0 trades/day outside the target range
WIN_RATE_PENALTY_PER_PCT_POINT = 3.0        # score lost per percentage point of win rate below the floor


def score_candidate(pnl_pct: float, n_trades: int, n_wins: int, days_evaluated: float) -> dict:
    """Composite optimizer objective: total return, penalized for
    landing outside TARGET_TRADES_PER_DAY_RANGE or below
    MIN_WIN_RATE_FLOOR. Both walkforward.py's and p4_search.py's
    objective()/run_grid_search() call this on every candidate instead
    of returning pnl_pct directly, so the two optimizers can't silently
    diverge on what "better" means (same standing rule as the SL/TP math
    above: shared scoring logic lives here only).

    Returns a dict (not just the score) so every call site can surface
    the real numbers behind a candidate — n_trades/win_rate/trades_per_day
    — not just the opaque composite value, which previously hid what the
    "best" params actually DO beyond their aggregate return.

    `n_trades`/`n_wins` count only real closed trades (SL/TP/force-close
    exits) — never the end-of-window mark-to-market used for ranking
    only (see both _evaluate_params()'s docstrings), since that's not a
    trade that was ever actually realized.
    """
    win_rate = (n_wins / n_trades) if n_trades > 0 else 0.0
    trades_per_day = (n_trades / days_evaluated) if days_evaluated > 0 else 0.0

    score = pnl_pct

    lo, hi = TARGET_TRADES_PER_DAY_RANGE
    if trades_per_day < lo:
        score -= (lo - trades_per_day) * FREQUENCY_PENALTY_PER_TRADE_PER_DAY
    elif trades_per_day > hi:
        score -= (trades_per_day - hi) * FREQUENCY_PENALTY_PER_TRADE_PER_DAY

    if n_trades > 0 and win_rate < MIN_WIN_RATE_FLOOR:
        score -= (MIN_WIN_RATE_FLOOR - win_rate) * 100.0 * WIN_RATE_PENALTY_PER_PCT_POINT

    return {
        "score": score,
        "pnl_pct": pnl_pct,
        "n_trades": n_trades,
        "win_rate": win_rate,
        "trades_per_day": trades_per_day,
    }
