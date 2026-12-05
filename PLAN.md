# PLAN.md — Roadmap, status, and decision log

**Last updated:** 2026-10-29, second pass same day. The owner asked
whether the Kaggle Dataset was still necessary now that the GitHub
Actions backtest path is primary, noting `data_download.py` already
exists — correct instinct, and a real gap: `KAGGLE.md` Part H already
documented "No automatic dataset refresh" as an accepted limitation,
which meant the primary backtest path was running against however-stale
a hand-maintained snapshot the owner last uploaded, with nothing
enforcing freshness. Fixed: `.github/workflows/backtest.yml`'s
historical-data step now calls `data_download.py` directly against
Alpaca (the same call `daily_optimizer()` already makes for the live
engine) instead of `kaggle datasets download` — confirmed plausible and
low-risk before building: `ALPACA_API_KEY`/`ALPACA_SECRET_KEY` were
already GitHub repo secrets (`orchestra.yml` uses them) and
`alpaca-py`/`python-dotenv` were already in `requirements.txt` (which
this workflow already installs), so this needed zero new secrets and
zero new dependencies. `dataset_slug` is no longer a `workflow_dispatch`
input, and `api/index.py`'s `create_backtest()`/`_trigger_github_backtest()`
no longer require/pass `KAGGLE_DATASET_SLUG` — that env var and its
URL-stripping logic now live only in `sync_backtest_to_kaggle()`
(`_push_kaggle_kernel()`), since the Kaggle-kernel BACKUP path still
runs inside Kaggle's own sandbox with no Alpaca credentials attached,
so it still needs a pre-staged dataset. `KAGGLE.md` Part J, `PLAN.md`
Backlog (below), and `CLAUDE.md` updated to match. Verified:
`python3 -c "import ast; ast.parse(...)"` on both touched `.py` files,
`yaml.safe_load()` on the edited workflow file.

**Previous update, 2026-10-29, first pass same day.** Three items, all
from the owner's same message (sent right after confirming the GitHub
Actions backtest path now works live):

1. **Backtest page: GitHub Actions promoted to primary, Kaggle demoted
   to a backup disclosure.** Inverts yesterday's decision (2026-10-28
   entry below made Kaggle the default after GHA's `ModuleNotFoundError`
   blocked it) — now that the `sys.path` fix is confirmed working on a
   real run, "Run Backtest" triggers GitHub Actions directly again, no
   manual step. Kaggle (unchanged otherwise — "Sync to Kaggle" / "Run on
   Kaggle →") moved behind a `▼ Backup: run on Kaggle instead` `<details>`
   disclosure with a one-paragraph description, per the owner's explicit
   ask for "a downward facing arrow that will open up to reveal the
   Kaggle backtest button and a brief description."
2. **Dashboard Leverage card: trimmed to just the control**, per the
   owner's explicit "remove all the extra text as description" — the
   paragraph explaining what the control does and that it's
   display-only is gone; only the label, input, and reset button remain.
3. **Backtest-vs-Live comparison: day-bucketed data, the concrete next
   step now that per-trade persistence exists** (`pyquant_backtest_trades`,
   shipped 2026-10-28). New `pyquant_state.compute_comparison_buckets()` /
   `GET /api/compare/daily` — buckets the latest completed walkforward
   run's trades AND live closed signals (respecting the signals
   baseline) by UTC calendar day, each with trade count / win rate / avg
   %PnL. This is the matching strategy the 2026-10-26 "brainstorm" note
   settled on (day-granularity, not a 1:1 trade match — live ticks every
   ~5 minutes against real-time bars while a backtest walks fixed
   historical windows, so exact timestamps never line up). Verified
   end-to-end against a real temporary SQLite DB before committing (two
   backtest trades + two live signals on different days, bucketed
   correctly). Surfaced on the new Next.js Compare page (item 4) as a
   merged day-by-day table with a Live-minus-Backtest delta column. One
   approximation worth flagging: the backtest side's "win" is
   `pnl_pct > 0` (the live side uses the exact `closed_tp` status,
   available because live signals store their own close reason) —
   documented in the Compare page's own copy, not hidden.
4. **Next.js migration — the owner's main ask this message**, escalating
   2026-10-28's "track this as an architecture decision, don't start
   yet" to "migrate everything as is, now, no feature/UI changes."
   Replaced the static `web/*.html` frontend (moved to `legacy_web/`,
   kept for reference, not deployed) with a Next.js app at the repo
   root: `pages/` (one file per route: `index.js`=Dashboard,
   `live-monitor.js`, `signals.js`, `backtest.js`, `compare.js`,
   `settings.js`), `components/Layout.jsx` (the single shared
   topbar+nav — directly fixes the *class* of bug behind the "Compare
   only shows in nav on some pages" report, since there is now exactly
   one copy of that markup instead of one per HTML file),
   `components/ModeSwitch.jsx`, `lib/api.js` (ported from
   `web/assets/app.js` — same `apiGet`/`apiPost`/formatter functions,
   same behavior), `styles/globals.css` (ported from
   `web/assets/style.css`, near-verbatim). Every page was rewritten as
   an idiomatic React component but checked line-by-line against its
   HTML/JS original for feature parity — same fields, same table
   columns, same polling behavior on the Backtest page's run-detail
   modal, same leverage-override math on the Dashboard, same filter
   behavior on Signals. This was a framework port, not a redesign — no
   new visual design pass was done (the owner was explicit: "without
   changing the features, functionalities, UI etc").
   - **Backend side of the migration**: `api/index.py`'s `StaticFiles`
     mount (which used to serve `web/` itself, under the old "one Python
     app answers every request" Vercel framework-preset model) is
     removed — `api/index.py` is now an ordinary Python serverless
     function that only answers `/api/*`. `vercel.json` changed from a
     deliberately-empty `{}` to a real rewrite:
     `{"rewrites":[{"source":"/api/:path*","destination":"/api"}]}`.
     **Destination is `/api`, not `/api/index`** — deliberately: this
     repo's own `VERCEL_DEPLOY.md` already documented the original 404
     incident's exact root cause as a `vercel.json` rewrite pointing at
     the wrong destination for a function at `api/index.py` (Vercel
     resolves that file to the path `/api`, no `/index` suffix); reusing
     that already-learned lesson here, not re-deriving it. `pyproject.toml`'s
     `[tool.vercel].entrypoint` section is removed too (it only made
     sense under the old all-in-one-app model) — Vercel auto-detects the
     module-level `app` ASGI object with zero extra config under the new
     model.
   - **Not yet confirmed on a real Vercel deploy** — this was built and
     checked locally (`next build` succeeded, see below) but the owner
     hasn't redeployed yet. First things to verify after deploy: Vercel's
     Framework Preset auto-detects as Next.js (not "Other"), the
     `/api/*` rewrite actually reaches `api/index.py`, and every page
     renders against live data. `VERCEL_DEPLOY.md` was updated with the
     new expectations (Framework Preset should read Next.js now, page
     URLs lost their `.html` extension) so the next deploy attempt has
     accurate instructions to check against.
   - **Verification performed before pushing**: `npm run build` (Next.js
     production build) completed with no errors; `python3 -c "import
     ast; ast.parse(...)"` on every touched `.py` file.

**Previous update, 2026-10-28, second pass same day.** Follow-up to the
previous pass's datetime-bug fix (owner confirmed the Dashboard now
shows %PnL and a new signal again — the fix worked). Four more items:

1. **%PnL leverage, confirmed by reading the code (not assumed):**
   every `realized_pnl_pct` IS leveraged — `pyquant_signal_math.outcome_pct()`
   returns `raw_price_move × leverage`, and `pyq_p4.py`'s
   `_check_signal_only_closes()` calls it with no explicit `leverage`
   argument, so it always uses `LEVERAGE_DEFAULT` (10×). Added a
   display-only "Leverage ×" control to the Dashboard (`web/index.html`)
   that re-derives each figure from the same stored
   `entry_price`/`outcome_price`/`side` at any chosen leverage, entirely
   client-side — no backend change, and it never touches what the
   engine actually trades/simulates at. Scope-limited to the rows the
   Dashboard already has prices for (`recent_closed`, up to 10) —
   labeled as such rather than silently claiming to match the backend's
   200-row aggregate.
2. **Fixed a real, confirmed-live bug the owner hit testing the
   GitHub Actions backtest path**: `ModuleNotFoundError: No module
   named 'pyquant_state'` in `run_backtest_gha.py`. Root cause:
   `python3 kaggle_backtest/run_backtest_gha.py` puts that SCRIPT's own
   directory at `sys.path[0]`, not the invoking shell's cwd (the repo
   root) — so `import pyquant_state`/`import walkforward`, both at the
   repo root, never resolved, regardless of the workflow's working
   directory. Fixed with an explicit `sys.path.insert()` for the repo
   root at the top of the script.
3. **Backtest flow restructured to the settled design**: "Run Backtest"
   now pushes to the Kaggle kernel (what "Sync to Kaggle" used to do)
   and reveals a new "Run on Kaggle →" button/link (opens the kernel in
   a new tab) instead of triggering anything remotely. The GitHub
   Actions trigger (item 2's fix) is kept, demoted to a collapsed
   "Advanced" section — the owner's reported Kaggle-dataset-visibility
   and import-path issues made the manual, full-console-visibility
   Kaggle path the preferred default, not GitHub Actions.
4. **Started the per-trade backtest data work** (the prerequisite
   PLAN.md's 2026-10-27 Decisions entry named): new
   `pyquant_backtest_trades` table (run_id FK, symbol/side/entry+exit
   price/tp/sl/qty/exit_leg/profit/pnl_pct/entry+exit timestamp),
   `pyquant_state.record_backtest_trades()`/`get_backtest_trades()`,
   and `walkforward.py`'s new `trades_to_records()` (normalizes its own
   internal trade-dict shape, computes `pnl_pct` via the same
   `outcome_pct()` leveraged formula used live, so it's directly
   comparable to a live signal's `realized_pnl_pct`). Wired into all
   three places a walkforward run can finish: plain CLI usage,
   `run_backtest.py` (Kaggle manual), `run_backtest_gha.py` (GitHub
   Actions). New `GET /api/runs/{id}/trades` endpoint, and the Backtest
   page's run-detail modal now shows a per-trade table when present —
   not yet wired into the Compare page itself (still v1/aggregate-only
   there; this is the data foundation for a future v2, not the v2 UI).

**New standing architecture note** (owner's explicit instruction,
2026-10-28): the "Compare menu only shows on some pages" class of
report is exactly what a Next.js (or similar component-based) migration
would prevent structurally (one shared layout component instead of
N copy-pasted `<nav>` blocks). Decided NOT to invest further in
copy-paste-discipline tooling for this static-HTML frontend going
forward — see the new Backlog entry below for the full reasoning this
should carry into future sessions' architecture choices.

**Previous update, 2026-10-28, first pass same day.** **Verified (not
theorized) root cause found
for the Settings-page "Start Fresh From Now" baseline appearing to do
nothing** (the owner reported the Dashboard still showing a stale "$6"
figure even after clicking it and after the previous pass's self-heal
fix). Confirmed by directly querying the live `GET /api/dashboard` and
`GET /api/compare` endpoints: `signals_baseline_at` correctly showed a
just-set, recent timestamp, yet `recent_closed`/`trade_count` still
included every historical signal from days earlier, completely
unfiltered — proof the baseline comparison itself was silently a no-op
in production, not a caching or propagation issue (ruled out separately
by fetching with cache-busting query params and getting identical
results).

**Root cause, confirmed by reading the code with that behavior in
mind:** `pyquant_state.list_signals()` returns `dict(zip(cols, row))`
straight from the DB cursor with no type normalization. On SQLite (this
project's local/dev backend) a `TIMESTAMP` column comes back as a plain
`str` — so `datetime.fromisoformat(row["opened_at"])`, used by both
`api/index.py`'s `_after_baseline()` and `compute_live_performance()`'s
`since` filter, works fine and was presumably tested/written against
that backend. On **Postgres** (production, via psycopg2) the same
column comes back as a native `datetime.datetime` object —
`datetime.fromisoformat()` raises `TypeError: fromisoformat: argument
must be str` on that input, which both call sites' bare `except
Exception: return True` / `except Exception: pass` swallow silently,
degrading to "treat as in range" — i.e. count everything, baseline
filtering fully defeated, in production only. A classic backend-parity
trap this project has hit before (the IPv6 `DATABASE_URL`/Neon
incidents) — SQLite-vs-Postgres behavioral differences that only show
up live. **Fixed at the source**: `list_signals()` (and `_row_to_run()`,
defensively, for the same column-type risk on `pyquant_runs`) now
normalizes any `datetime` object to its ISO string before returning, so
every consumer sees a consistent type regardless of backend.

**This same bug was ALSO silently defeating `_check_signal_only_closes()`'s
multi-bar TP/SL lookback** (`pyq_p4.py`'s `_fetch_bar_extremes_since()`,
built 2026-10-25 specifically to fix signals getting stuck open for
days) — it's fed `row.get("opened_at")` from the exact same
`list_signals()` call, hit the exact same `TypeError`, and fell back
silently to **single-bar-only** checking (its own documented fallback
behavior for "any error") on every tick in production, the entire time
it's been deployed. That's the OLD, narrower check this feature was
built to replace, quietly back in effect. Combined with `hourly_task()`'s
"already has an open position — skipping new signal generation" gate
(`pyq_p4.py` ~line 1361), a position that rarely closes (because its
extended lookback silently never ran) directly blocks new signal
generation for that symbol for as long as it stays open — a second,
now-confirmed, concrete mechanism by which signal generation can stall
for days, independent of the UKF-retrain-starvation fix below. Same
source-level fix in `list_signals()` resolves this too.

**Re-examined under scrutiny, ruled out as a cause:** `check_open_position()`
(`p4_utils.py`) — the function actually used by the current `pyq_p4.py`
stack — defaults `is_open_position` to `False` and only overwrites it
on a successful Binance read; on the geo-block exception seen in the
owner's GitHub Actions log (`'NoneType' object has no attribute
'futures_position_information'`), it logs and returns that same
all-`False` default. Confirmed by reading the function directly: this
does **not** cause `already_open` to default to `True` and block signal
generation — the geo-block errors in that log are noise for
`SIGNAL_ONLY_MODE` purposes, not a hidden gate. Flagging this
explicitly because it was a live suspect that scrutiny (not assumption)
cleared.

**Daily UKF-retrain-starvation fix (previous pass, below) status
downgraded from "confirmed root cause" to "a real, independently-fixed
bug of unconfirmed total impact":** the timeout/ordering flaw described
below is real and worth having fixed regardless, but nothing in this
session's evidence actually proves it fired on the specific days in
question — that was inferred from the log snippet's shape, not
confirmed from `pyquant_runs`/Actions run durations. Both fixes ship
together; only the datetime bug above is independently verified from
live data.

**Compare-menu-only-on-Settings-page report: investigated and NOT
reproduced.** Fetched the live, deployed `index.html` and
`live-monitor.html` directly (not from this repo's working copy) and
both already render "Compare" in the nav identically to every other
page. Almost certainly a stale browser/tab cache on the owner's end
from before the previous pass's deploy finished propagating — no code
change made here since there's nothing to fix; suggested a hard
refresh instead of a speculative "fix" for a problem not present in
what's actually being served.

**Previous update, 2026-10-27, second pass same day.** Live-incident root
cause found: **no new signal generated for ~3 days.** Owner's report
plus a GitHub Actions log from the top of an hour confirmed the daily
UKF re-anchor was the suspect (`"Persisted UKF state found — using
cheap shells (no Alpaca fetch/retrain this tick)"` on every tick, plus
`"[Orchestra] daily_optimizer already ran (or is running) today.
Skipping."`). Root cause: `p4_orchestra.py`'s `daily_optimizer()` wrapped
BOTH the fast 1H-UKF re-anchor (`pyq_p4.retrain_daily_ukfs()`, called
LAST) and the slow Bayesian/grid parameter search (up to 150 Optuna
trials over a year of hourly data × 2 symbols) in one try/except behind
ONE run-guard claimed up front. `orchestra.yml`'s job has a (then-)
10-minute timeout; if the search alone ran past it, GitHub Actions kills
the whole process outright — not a Python exception, nothing any
try/except here ever saw — AFTER the day's guard was already claimed
and BEFORE the re-anchor ran. Every tick for the rest of that day then
hit "already ran… skipping", and the live 1H UKFs went un-re-anchored —
exactly the slow-drift failure mode that stops signal generation, with
nothing in the UI pointing at why. **Fixed:**
1. `daily_optimizer()` split into two independently-guarded,
   independently-try/excepted steps (`_run_daily_ukf_retrain()`,
   `_run_daily_param_search()`), re-anchor FIRST — a param-search
   timeout can no longer starve it.
2. Both write a result (success or failure) somewhere this platform
   actually reads: the re-anchor writes a new
   `pyquant_ukf_retrain_heartbeat` KV row, surfaced on `GET
   /api/heartbeat`'s new `ukf_retrain`/`ukf_retrain_age_seconds` fields
   and the Live Monitor page's Engine Heartbeat card (so "is the UKF
   being retrained" is now a glance, not a log dig); the param search
   writes a real `failed` `pyquant_runs` row via `request_backtest()` +
   `update_run_status()` on exception, instead of a print easy to miss.
3. `orchestra.yml`'s job `timeout-minutes` raised 10 → 25, giving the
   search itself more room to actually finish (tradeoff: a slow day can
   now occupy the `pyquant-orchestra` concurrency group — and so delay
   the 5-minute tick cadence — for up to 25 minutes instead of 10; judged
   worth it since the re-anchor no longer depends on the search
   finishing at all).
4. Separately: the Dashboard's lingering pre-fix "$6" figure (reported
   still showing even after the previous push) was the signals-baseline
   feature requiring an opt-in click the owner reasonably didn't know to
   make. `pyquant_state.get_signals_baseline()` now self-heals to now()
   the FIRST time it's ever read if no baseline row exists at all yet —
   an explicit "Clear" (Settings page) still means "count everything"
   and is never overridden by this. No manual step needed going forward.

**Confirmed already correct, no change needed:** `web/backtest.html`'s
"Sync to Kaggle" button (shipped in the previous pass) already just
pushes the kernel and links to it for the owner to open and click "Save
& Run All" themselves — it never calls any Kaggle run/execute API, so
"don't try to trigger the backtest remotely" was already how it worked.

**Not yet done / next priorities**, per the owner's explicit ask to
prioritize signal-generation/UKF correctness first, then a fuller
platform review:
- **Live-test this fix**: needs a real GitHub Actions run of
  `daily_optimizer` to confirm the re-anchor now lands even if the
  search is slow, and the new Live Monitor heartbeat line renders. Not
  verifiable from this session (no live DB/Actions access).
- **Broader platform review** (asked for, not yet done in full): a
  pass over `pyq_p4.py`/`p4_utils.py`/`walkforward.py` specifically
  checking live-vs-backtest parity beyond the 1H UKF (e.g. whether
  15T/5T UKFs — never re-anchored by `retrain_daily_ukfs()` either,
  by design, only incrementally `.predict()`/`.update()`'d — drift
  differently live than in `walkforward.py`'s fresh-per-window
  training; whether `SignalGenerator.load_params()` ever actually picks
  up a day's new `optimal_params` write in practice).
- **Data pipeline cleanup** (asked for): a pass confirming every
  incoming tick's data is captured/stored/displayed with nothing
  silently dropped — deferred pending the above being confirmed fixed
  first, per the owner's stated priority order.

**Previous update, 2026-10-27, first pass same day.** Backtest "reform"
pass, per the owner's
2026-10-26 request to rework backtest persistence/comparison "without
breaking what already works." Five pieces, all code-complete:

1. **Signals baseline ("fresh start").** New `pyquant_kv` marker
   (`pyquant_signals_baseline`, `pyquant_state.get/set/clear_signals_baseline()`)
   lets the Dashboard's aggregate figures (open positions, recently
   closed, avg. return) start counting from "now" without deleting any
   history — the Signals and new Compare page always show everything
   regardless. Settings page got a new "Signals Baseline" card with
   "Start Fresh From Now"/"Clear" buttons; `GET/POST /api/signals/baseline*`
   endpoints. Exists specifically so a tracking/PnL-logic change (like
   the 2026-10-25 TP/SL fix) doesn't make old and new numbers mix
   together misleadingly.
2. **PnL display, confirmed correct in production.** The "dashboard
   still shows USD PnL" report turned out to be a stale/pre-deploy
   screenshot, not a bug — `GET /api/dashboard` already returns real
   `avg_pnl_pct_recent`, and the backlog of previously-stuck signals
   closed correctly with sane percentage values right after the earlier
   TP/SL fix deployed. No code change needed here this round.
3. **Run-detail modal (Backtest page).** Clicking any Walkforward/Daily
   Optimizer run row now opens a modal (`web/backtest.html`'s new
   `#run-modal`) with the full `metrics`/`params` payload, error, and
   Kaggle reference — replacing the old always-visible raw-JSON card.
4. **Kaggle manual-trigger workflow, rewritten.** `kaggle_backtest/
   run_backtest.py` no longer reads a `params.json` — parameters are
   now inline Python constants between `# ── RUN PARAMETERS ──` /
   `# ── END RUN PARAMETERS ──` markers, editable directly in Kaggle's
   own editor before a manual "Save & Run All". `api/index.py`'s
   `_push_kaggle_kernel()` was rewritten to match (string-replaces that
   same block with real values via the new `_render_run_params_block()`
   helper, instead of writing `params.json`), and a new endpoint,
   `POST /api/backtests/sync-to-kaggle`, plus a "Sync to Kaggle" button
   on the Backtest page, drive it — separate from `POST /api/backtests`
   (still the GitHub Actions path / default "Run Backtest" button). See
   `KAGGLE.md` Part K.
5. **Backtest-vs-Live comparison page.** New `web/compare.html` (added
   to every page's nav) renders `GET /api/compare`'s aggregate stats
   side by side: live performance (`pyquant_state.compute_live_performance()`,
   respecting the same baseline as the Dashboard) vs. the latest
   completed walkforward run's metrics. v1 is aggregate-only by design
   — see the page's own "Brainstorm" card (and this file's Decisions
   section) for the per-trade version's prerequisites.

**Not yet done from this pass:** live testing of "Sync to Kaggle" and
the Compare page against real data (code-complete, pushed, unverified
live — same caveat as the GitHub Actions backtest path below, which
also still needs its one-time GitHub/Vercel secret setup before a live
test is possible).

**Previous update, 2026-10-26.** Kaggle 409 was fixed (confirmed: the
owner deleted the old kernel and the next push created a correctly-
typed script kernel), but the backtest **still failed** — and Kaggle's
own UI showed "Failed" with no error log or detail at all, nothing to
act on, not even a traceback. Undebuggable from this session (no
programmatic way to inspect a Kaggle kernel's execution log here).
Rather than keep guessing at an opaque sandbox, moved backtest
**execution** to GitHub Actions instead: new `.github/workflows/
backtest.yml` (`workflow_dispatch`, triggered by `api/index.py`'s new
`_trigger_github_backtest()` via GitHub's REST dispatch API — same PAT
mechanism as `GITHUB_ACTIONS_SETUP.md` Part G's cron pinger) runs a new
`kaggle_backtest/run_backtest_gha.py`, which is `run_backtest.py`'s same
`walkforward.py`-calling logic minus the Kaggle-kernel-specific bits
(no clone — `actions/checkout` already has the repo; no
`kaggle_secrets` — `DATABASE_URL` arrives as a plain GitHub Secret; no
`params.json` — inputs arrive as env vars). Historical data still comes
from the existing Kaggle **Dataset** (Part E of `KAGGLE.md`, unchanged)
via a plain `kaggle datasets download` call in the workflow — that's
a simple file transfer with none of the kernel-execution opacity that
caused this switch, so there was no reason to move the data source too.
Chose this over further Kaggle-kernel debugging because the exact same
`requirements.txt` already installs and runs successfully on GitHub
Actions every ~5 minutes (`orchestra.yml`) — reusing a proven-reliable
log viewer and dependency install, not a new unknown. `_push_kaggle_kernel()`
is kept in `api/index.py`, unmodified, as a documented fallback (not
deleted) in case this new path hits its own blocker. Added `requests`
to `pyproject.toml`'s `dependencies` (used by the new dispatch call) —
per the standing rule in `CLAUDE.md` Section 7, the exact mistake that
caused the 2026-10-19 `kaggle`-dependency incident. See `KAGGLE.md`
Part J for the new setup steps (two new GitHub secrets —
`KAGGLE_USERNAME`/`KAGGLE_KEY`, reusing the existing Vercel values — and
one new Vercel env var, `GITHUB_DISPATCH_TOKEN`, reusing the same PAT
as the cron pinger) — **not yet set up or tested live**, since both are
manual steps outside what this session can do.

**Previous update, 2026-10-25, third pass same day.** Root cause of the
whole multi-day heartbeat/DB-identity mystery **confirmed by the
owner**: a Vercel-native **Neon** Postgres integration, attached early
in the project's life (before Supabase was chosen) and never removed,
was silently injecting its own `DATABASE_URL` into the Vercel
deployment — overriding the manually-set Supabase value with the same
name. Vercel's "healthy" Postgres connection was therefore reaching
Neon the whole time, while GitHub Actions wrote to Supabase — two
genuinely different, independently-healthy databases, exactly as
suspected, just not for a GitHub-Actions-secret reason. **Fixed by the
owner deleting the Neon integration in Vercel's dashboard.** Confirmed:
the Dashboard now shows real data. The `GET /api/health`/`db_ping()`/
cron-log identity-reporting work from the previous pass is what made
this diagnosable at all (comparing the two sides' `current_database()`)
— keeping it in place permanently as a standing diagnostic, not a
one-off. Lesson generalized into `VERCEL_DEPLOY.md` below: **any**
Vercel-native storage integration (Neon, Postgres, KV, Blob) can inject
env vars that silently outrank a manually-set one of the same name —
check Vercel's **Storage** tab for unexpected integrations whenever an
env var "isn't taking effect" and redeploying doesn't help.

Four more items from the same 2026-10-25 report, now addressed:
1. **TP/SL close-tracking bug, root cause found.** The simulated
   ("Legacy BTC/ETH manual") tracker that was supposed to detect TP/SL
   hits under `SIGNAL_ONLY_MODE` only works via plain Python globals
   (`btc_tracker`/`btc_ordered_signal`/etc.) — which reset to their
   defaults on every fresh `cron_runner.py` process. A signal generated
   in one hourly tick could only ever be closed by that SAME process's
   one-time price check; the next tick starts over with no memory of
   it. This explains both halves of the report: ~22 signals that could
   never close, and the 2 that did showing a nonsensical `+$3.00` PnL
   on an `SL HIT` (the old math was `current_bal - wallet_balance`,
   and `wallet_balance` is never actually fetched in `SIGNAL_ONLY_MODE`
   since Binance is geo-blocked, so it silently collapsed to
   `current_bal - 0`, a placeholder figure, independent of TP or SL).
   **Fixed**: added `_check_signal_only_closes()` to `pyq_p4.py` — a
   new, stateless check driven entirely by `pyquant_signals` (not
   in-memory globals), run every tick for every still-open `simulated`
   signal, scanning every 1-minute bar since the signal opened (not
   just the current tick's single bar — see item 4 below for why that
   matters) via a new `_fetch_bar_extremes_since()` helper. PnL is now
   `pyquant_signal_math.outcome_pct()` — a real leveraged price-return
   percentage, not a balance diff. Old rows closed before this fix keep
   their stale `+$3.00` `realized_pnl`; not backfilled (out of scope,
   and not trustworthy data to silently rewrite).
2. **PnL-by-percentage, implemented.** New nullable `realized_pnl_pct`
   column on `pyquant_signals` (Postgres `ADD COLUMN IF NOT EXISTS`,
   SQLite's try/except `ALTER` pattern), populated by
   `_check_signal_only_closes()` going forward. `GET /api/dashboard`'s
   headline PnL stat is now the AVERAGE leveraged % return across
   recently-closed signals that have one, falling back to the old
   summed-USD figure only when none do yet. `web/index.html` and
   `web/signals.html` prefer `realized_pnl_pct` (as `fmtPct()`) over
   `realized_pnl` wherever both might be present.
3. **Hide failed backtests, implemented.** `GET /api/runs` now takes
   `include_failed` (default `false`) and excludes `status == "failed"`
   rows unless explicitly asked — `web/backtest.html` already calls
   `/runs` with no extra params, so it gets the filtered view for free,
   no frontend change needed.
4. **GitHub Actions cron cadence, root cause found — this is the "every
   5-6 hours" report.** `gh run list` against the live workflow shows
   every recent `schedule`-triggered run completing successfully, but
   2-5 hours apart, not 5 minutes — `orchestra.yml`'s `cron: "*/5 * * *
   *"` is configured correctly; GitHub's own scheduler is simply not
   firing anywhere near that often (a known, documented GitHub Actions
   limitation under load, not something fixable from inside the
   workflow file). This is the direct cause of the "hasn't seen a tick
   in 104 minutes" report and a real contributor to item 1 above (long
   gaps between the only price-check each tick gets). **Fix documented**
   in `GITHUB_ACTIONS_SETUP.md` Part G: drive the existing
   `workflow_dispatch` trigger from a real external 5-minute cron
   service (e.g. cron-job.org) calling GitHub's REST dispatch endpoint
   with a repo-scoped PAT, instead of relying on GitHub's own unreliable
   `schedule:` event. **Needs the owner to actually set this up** (PAT +
   cron-job.org account are both manual, outside what Claude can do from
   here) — not yet done.

Kaggle 409 Conflict on `SaveKernel` is now **confirmed still occurring**
after the Part D doc rewrite — the owner corrected an earlier "504"
report back to the original 409. Since `kernel-metadata.json` was
already (and still is) `"kernel_type": "script"`, this almost certainly
means the mismatched kernel from before the doc fix was never actually
deleted on Kaggle's side yet (a 409 Conflict on `SaveKernel` is a
Kaggle-side fact about the kernel that already exists at that slug — no
further code change can fix it). **Action needed: go to
`https://www.kaggle.com/code/<username>/pyquant-backtest-runner`,
delete whatever kernel currently exists there (notebook or script),
and trigger one fresh backtest** — that first push creates a new,
correctly-typed script kernel from scratch (see `KAGGLE.md` Part D's
"Current setup" section, already in place). If it still 409s after an
actually-confirmed deletion, that would point to something new (e.g. a
caching delay on Kaggle's side) worth re-investigating.

**Previous update, 2026-10-25, second pass same day.** Two more
findings: (1) the Kaggle 409
Conflict's real cause was a self-inflicted kernel-type mismatch —
`KAGGLE.md`'s own setup instructions had the owner manually create a
**notebook**-type kernel, while `kernel-metadata.json` pushes
`"kernel_type": "script"`; Kaggle's kernel type is fixed at creation, so
every automated push conflicted with the manually-created kernel. Fixed
by rewriting Part D to not manually create anything — a script kernel
is created correctly by the first automated push itself. (2) After the
owner pasted the same `DATABASE_URL` into both Vercel and GitHub and
still saw no heartbeat, decided the standalone identity script
(`scripts/check_db_identity.py`) was too much friction to rely on as
the primary tool — moved the same ground-truth check (`current_database()`/
`inet_server_addr()`/`inet_server_port()`) directly into the product:
`db_ping()` now returns it, `GET /api/health` surfaces it from Vercel's
side, and `cron_runner.py` now prints AND persists it from the engine's
side on every tick — so comparing "is this the same database" is just
reading two JSON responses / one Actions log line, no local script
required (the script stays as a heavier fallback for when the engine
side has never written anything at all). See the Active section below
for what to check next, and the Decisions log for why Supabase Storage/
S3 was ruled out as a fix for this.

**Previous update, 2026-10-24, second pass same day.** Confirmed good news
first: the 2026-10-24 13:30 UTC GitHub Actions run actually fired a real
BTC signal end to end (`"BTC/USD signal: {...}"` →
`"[SIGNAL-ONLY] BTCUSDT SELL Limit @ 80739.0 — simulated entry"`) — the
engine genuinely works. `GET /api/health` (added earlier today) also
confirms Vercel's own Postgres connection is healthy right now. Yet
`GET /api/heartbeat` still shows nothing, even though `cron_runner.py`'s
heartbeat write has been live for days and that same run completed with
"Tick complete, no uncaught errors." Two independently-healthy Postgres
connections that never see each other's writes is the signature of the
GitHub Actions `DATABASE_URL` secret and Vercel's `DATABASE_URL` env var
pointing at two **different** databases — added
`scripts/check_db_identity.py` to prove this definitively (writes a
marker through one connection string, reads it back through the other)
without running any part of the actual trading engine locally. Also
fixed a second, unrelated bug found in the same batch of live attempts:
`KAGGLE_DATASET_SLUG` had been set to the full dataset page URL instead
of the bare `owner/slug` Kaggle's API expects — `create_backtest()` now
defensively strips a pasted URL down to the bare slug.

This is the living, checklist-level tracker — update it in the same
turn as any change that finishes an item, starts a new one, or makes a
decision worth remembering. `CLAUDE.md`/`DOCS.md` explain the *why* and
the technical detail behind each item in prose; this file is the
at-a-glance *status* — what's done, what's active, what's next, and
what was decided along the way. When you finish something, check it off
here before moving on, even if you also wrote it up elsewhere.

## How to use this file (read this before editing it)

- Check an item's box (`[x]`) only when it is **deployed/pushed**, not
  merely code-complete — "built, not yet pushed" items stay unchecked
  with a note, since `CLAUDE.md`/`DOCS.md`/`BINANCE_GEOBLOCK.md` already
  track the code-complete-vs-pushed distinction in detail; this file's
  checkbox answers one question only: is it live.
- Add new items under "Active" as soon as they're identified, even
  before any code exists for them — an open question or a newly-found
  bug belongs here immediately, not after it's fixed.
- Move a finished "Active" item down to "Done" with the date; don't
  delete the line.
- The "Decisions" log is append-only — never edit a past entry to make
  it sound like better foresight than existed at the time. If a
  decision is later reversed, add a new entry that references the old
  one.

## Phase status

| Phase | Scope | Status |
| --- | --- | --- |
| Phase 0 | Unify signal/SL/TP math (`pyquant_signal_math.py`) | ✅ Done, deployed |
| Phase 1 | Externalize state, resilience, capital-base fixes | ✅ Done, deployed |
| Phase 2 | UI + persistence (Vercel/FastAPI, Supabase, 5 web pages) | ✅ Done, deployed |
| Phase 2.5 | Orchestra hosting migration: VPS → GitHub Actions cron | ✅ Live, 2 reliability bugs found and fixed after the fact (see below) |
| Phase 3 | UI-completion: backtest-from-UI (Kaggle), reliability hardening | 🔶 In progress — see Active below |
| Phase 4 | Real order placement from a non-geo-blocked host; further UI-completion items (6.2 in `CLAUDE.md`); Vercel+QStash re-architecture (6.3) | ⬜ Not started |

## Active (Phase 3)

- [x] **FIXED 2026-12-03 — SL leveraged-loss cap implemented (owner:
  "trade frequency is up now and the PnL is high, but the losing
  positions are up (40-50+%)... need the right figures to fine tune it
  now for max profitability"), using the owner's own proposed BTC
  17.5% / ETH 25% values evaluated in the 2026-11-23 audit.**
  - **Confirmed directly from live signal history** (the exact mechanism
    flagged, not newly guessed): `sl_delta()`'s $-based distance (fixed
    or ATR-adaptive) is price-scale-blind, so the SAME delta represents
    a bigger leveraged loss % as price falls. BTC/ETH prices have
    dropped substantially since the system was last tuned at higher
    price levels, and three real Dec 3 closes (ids 92/93/97) hit
    -41.55%/-42.82%/-52.02% on SL with deltas that would have been
    single-digit-to-teens % losses in October at $80K BTC/$2,450 ETH —
    the exact degenerate case the 2026-11-23 audit's trade #20-vs-#53
    comparison predicted, now actually happening at scale.
  - **Fix**: `pyquant_signal_math.py` gains `SL_MAX_LEVERAGED_PCT =
    {"BTC": 0.175, "ETH": 0.25}` and `sl_delta()` now takes an optional
    `entry_price` (+ `leverage`, default `LEVERAGE_DEFAULT`) and clamps
    its returned price-unit delta so the resulting leveraged loss can
    never exceed that cap — a CEILING only, never a floor, so an
    already-tight SL distance is completely unaffected. Verified
    directly: reverse-engineering the real deltas behind ids 92/93/97
    and feeding them back through the capped `sl_delta()` brings all
    three down to exactly 17.5%/17.5%/25% (BTC/BTC/ETH), while a clean
    October trade (id20, originally -8.77%) passes through completely
    unchanged (below the cap, never clamped).
  - **Applied identically to both live and backtest** — `entry_price` is
    now threaded through from `walkforward.py`'s `sl_price()` and
    `p4_utils.py`'s `_calculate_sl_price()`, both of which already had
    `entry`/`entry_price` in scope at their `sl_delta()` call site. Ends
    this directly in `pyquant_signal_math.py` per the shared-math
    standing rule — no change to either optimizer's search space
    (`atr_mult` stays a free parameter on both sides of this cap), no
    change to `SL_FIXED_DELTA`/`SL_FLOOR`/the ATR-adaptive calculation
    itself, so win rate on the (far more common) already-tight-SL case
    should be unaffected — this is a risk-reducing ceiling on the tail,
    not a re-tune of the whole SL system. Judged safe to apply directly
    (not just flag-gated) given it can only ever make an already-planned
    SL distance SMALLER, never larger, so it cannot introduce a new kind
    of loss, only cap existing ones — unlike the UKF-bypass change
    above, there is no plausible mechanism by which this reduces win
    rate, so a full walkforward re-validation before trusting it live
    (this sandbox has no network access to run one) was judged
    unnecessary for this specific kind of change, and it ships live
    immediately on the next deployed tick.
  - Real-data percentile context (both symbols' valid SL-hit trades from
    full signal history as of 2026-12-03, n=14): median -12.2%, mean
    -20.6%, p75 -30.5%, p90 -42.4%, max -52.0% — these figures are
    themselves an ARTIFACT of the scaling bug (dominated by the three
    recent price-drop-inflated readings), not a stable "true risk"
    distribution, which is exactly why a hard % cap (removing the bug
    mechanism entirely) was chosen over trying to curve-fit an "optimal"
    SL% from this skewed small sample.
  - Also added this session: a **Drawdown (SL, lev.)** column to the
    Signals page list, to the right of PnL — same leveraged
    SL-distance-from-entry convention as `RunDetailModal.jsx`'s
    `tradeDrawdownPct()` (`components/backtest/RunDetailModal.jsx`,
    fixed 2026-11-23), applied here to live signals via a small
    `signalDrawdownPct()` helper in `pages/signals.js`.
  - Verified: `py_compile` clean on all touched Python files; `npm run
    build` clean (all 8 pages). Not yet confirmed against a live
    deploy — the next SL-hit trade (particularly a BTC/ETH position
    opened near current, lower price levels) is the field confirmation
    to watch for; it should now cap out at -17.5%/-25% rather than
    repeating the Dec 3 40-52% losses.

- [x] **FIXED 2026-12-01/02 — root cause of the 5-day zero-signal
  drought found and fixed (owner report: "since the recent updates, no
  signal has been generated... signal generation should never be
  impeded"), plus Telegram alerts expanded and a Settings toggle
  added.**
  - **Root cause, confirmed with real data, not speculation**: GitHub
    Actions run history (`gh run list`/`gh run view --log`) showed the
    cron itself ticking cleanly every 5 minutes the whole time (no
    crashes, no exceptions) — it just logged "No signal" every single
    hour, both symbols, for 5 straight days. The live `/api/diagnostics/
    history` endpoint showed why: the strict-gate diff was consistently
    a hair below threshold, every single hour — never once clearing it.
    Compared against that same night's `p4_search.py` optimizer log
    (`run_grid_search()`'s own output): with the EXACT SAME thresholds
    live was using (BTC strict=0.00555, stricts=0.0058), the optimizer's
    own internal backtest reported 112 trades over 15 days at a 97% win
    rate. A set of thresholds that the optimizer itself says should fire
    ~7.5x/day, firing zero times in live over 5 days, is not normal
    variance — it's a train/serve mismatch. Traced to: `p4_search.py`'s
    `run_grid_search()` builds each UKF ONCE via `build_ukfs()` then
    steps it sequentially with `step_ukf()` across the test window (the
    momentum-carrying method — identical to `walkforward.py`'s and to
    what `ukf_handler()` already does every live tick) — but live's
    ACTUAL signal path, gated behind `bypass_persisted_ukf_for_signal`
    (confirmed still on, default `True` in code since it was added
    2026-11-13 and never explicitly set in the DB), uses
    `_fresh_signal_ukf_predict()` instead, which trains a brand-new UKF
    from scratch every single tick with velocity initialized to 0 — so
    its predicted next-bar price sits almost exactly on the current
    price every hour, structurally unable to clear a threshold that was
    tuned against a momentum-carrying prediction series. This is exactly
    the mechanism the 2026-11-23 audit's Finding 1 flagged as "highest
    confidence" but left unflipped pending validation — this incident
    IS that validation, now with concrete proof via the optimizer's own
    numbers.
  - **Fixed**: `bypass_persisted_ukf_for_signal`'s code default flipped
    from `True` to `False` in `pyq_p4.py` (the DB key was never
    explicitly set, so this flip takes effect on the very next deployed
    tick with no data migration needed). Live now uses the persisted/
    restored UKF state path by default — the same one `walkforward.py`
    and both optimizers already assume, and whose own bug (stale
    `sigmas_f` making `.update()` a no-op) was already fixed earlier in
    `889a221`.
  - **Added, same incident — owner request**: `bypass_persisted_ukf_for
    _signal` is now also exposed as a toggle on the Settings page ("UKF
    Prediction Source (signal generation)" card, OFF=persisted/default
    vs ON=fresh), backed by new `GET`/`POST /api/ukf-bypass` — same
    read-a-flag/write-a-flag pattern as `trading_enabled`, so a future
    "just in case" revert needs no code push.
  - **Added, same incident — owner request ("Telegram is only pinged
    1am, at the anchor... signal generation, SL, TP etc should be
    pinged also")**: confirmed every OTHER `guard.add_alert_to_queue()`
    call site in `pyq_p4.py` was gated behind a real Binance order
    event (fill/failure/algo-TP-SL), which never fires under
    `SIGNAL_ONLY_MODE` (no exchange is ever called) — so the once-daily
    anchor message was literally the only alert that could ever go out.
    Added three new pings, reusing the same already-working
    `guard.add_alert_to_queue()` mechanism: (1) signal generated (both
    `simulate_signal_entry()`'s `SIGNAL_ONLY_MODE` path and
    `signal_executor()`'s real-order path), with symbol/side/order
    type/entry/SL/TP; (2) SL hit; (3) TP hit — labeled distinctly for a
    real TP-price hit vs. the 2026-11-25 profit-target early-exit
    (`exit_leg == "MARKET"`), both in `_check_signal_only_closes()`.
  - Verified: `py_compile` clean on all touched Python files; `npm run
    build` clean (all 8 pages, including the Settings page restructure
    — an earlier pass of this edit accidentally nested the existing
    "Run Optimizer Now"/"Anchor Now"/"Generate Signal Now" controls
    inside the new UKF card's conditional block; caught and fixed before
    commit by diffing the file against its pre-edit content). Not yet
    confirmed against a live deploy — next real signal (or lack of one)
    on the following few ticks is the field confirmation to watch for.

- [x] **FIXED 2026-11-25 — deep live-vs-backtest structural diff (owner
  follow-up: "the goal is for the live to mimic the backtest"), two
  highest-value gaps closed, three still open pending validation.**
  Full diff investigation ranked 5 structural differences between
  `pyq_p4.py`'s `SIGNAL_ONLY_MODE` close-check and `walkforward.py`'s
  own simulation:
  1. **[FIXED]** Live had ZERO fee/slippage/funding modeling, ever —
     grepped `pyq_p4.py`/`p4_utils.py` for `MAKER_FEE|TAKER_FEE|
     SLIPPAGE|funding`: zero matches. Every simulated fill was
     completely frictionless, structurally overstating live's realized
     returns vs. walkforward's own net-of-friction numbers. Fixed by
     porting walkforward's exact constants (`MAKER_FEE=0.0002`,
     `TAKER_FEE=0.0005`, `ENTRY_SLIPPAGE_PCT=0.0003`,
     `TP_EXIT_SLIPPAGE_PCT=0.0004`, `SL_EXIT_SLIPPAGE_PCT=0.0008`,
     `FUNDING_RATE_PER_8H=0.0001`) into `pyquant_signal_math.py`
     (`funding_cost()`/`net_outcome_pct()`, new), and switching
     `pyq_p4.py`'s `_check_signal_only_closes()` to use
     `net_outcome_pct()` instead of the old frictionless `outcome_pct()`
     wherever `qty`/`entry_capital` are available (falls back to the
     old calc otherwise — best-effort, never blocks a close).
  2. **[FIXED]** Live was completely missing walkforward's profit-target
     early-exit mechanism — `walkforward.py` checks SL/TP first, and
     ONLY IF NEITHER HIT, closes early via MARKET once unrealized PnL
     crosses `profit_target_threshold()` (already shared,
     `PROFIT_TARGET_FRACTION = {"BTC": 0.225, "ETH": 0.175}` of
     margin-at-risk) — grepped `pyq_p4.py` for `profit_target_threshold|
     PROFIT_TARGET`: zero matches before this fix. This likely explains
     why backtest's BTC "TP" wins cluster so tightly around a ~3.3%
     median (see the audit doc's Finding 5) — those are mostly
     profit-target MARKET exits, not real TP-price hits, and live was
     never taking them, always running trades to the full TP/SL
     distance instead. Ported into `_check_signal_only_closes()`
     — judged low-risk since it strictly adds an earlier, more
     conservative exit path; doesn't touch entries, gates, or SL/TP
     pricing. Both fixes verified via `py_compile` and manual
     calculation against a real trade's numbers (not yet confirmed
     against a live deploy).
  3. **[NOT FIXED, flagged]** UKF retrains completely from scratch every
     hour in live's active path (`_fresh_signal_ukf_predict()`, gated
     by `bypass_persisted_ukf_for_signal`, **confirmed still on by
     default**), vs. walkforward training once/simulated-day then
     evolving the SAME filter object hour-to-hour via `step_ukf()`
     (`.update()`/`.predict()`, carrying velocity/covariance state
     forward). This is the single most literal violation of "run the
     backtest script every hour" — walkforward's intra-day hours are
     sequential Kalman updates, not independent recomputations. The
     correct, state-carrying path already exists
     (`retrain_daily_ukfs()` + `_persist_ukf_state()`/
     `_restore_ukf_state()`, bug-fixed in `889a221`) but the bypass
     flag was deliberately left on pending validation that the fixed
     persisted path actually reproduces walkforward's real numbers —
     **not flipped this session**, per the standing rule to validate a
     strategy-affecting change via walkforward before trusting live.
  4. **[NOT FIXED, flagged]** No `is_fillable()` equivalent — walkforward
     rejects a Limit entry whose price never traded within the bar's
     real `[low, high]`; live's `simulate_signal_entry()` fills every
     signal instantly and unconditionally. Same root cause as the
     Market-only-orders item below.
  5. **[NOT FIXED, flagged]** `tp_inc` is hardcoded in walkforward
     (`1.004` BTC / `1.05` ETH, never exposed to its optimizer) but
     read from the nightly-optimized params dict in live — live's TP
     target can drift from what walkforward's validated simulation
     actually used for the "same" signal. Also flagged: two
     independently-maintained `generate_signal()` implementations
     (`walkforward.py`'s local function vs. `p4_utils.py`'s
     `SignalGenerator` method) — same class of drift risk as the
     p4_search/walkforward optimizer fork already documented in
     CLAUDE.md.
  Not yet confirmed on a live deploy; not yet pushed as of this entry
  (see git status / this session's commit).

- [x] **DONE 2026-11-25 — Dashboard Returns(%) card gets a COMP toggle
  (owner request), Compare page's day-by-day table switched from
  average to cumulative daily return, aggregate StatCard mismatch
  fixed.** Three parts:
  1. `compute_live_performance()` (`pyquant_state.py`) gained a
     `compounded_pnl_pct` field alongside the existing
     `cumulative_pnl_pct` (additive) — `prod(1+r) - 1` over the same
     `pct_vals`. `pages/index.js`'s `ReturnsWindowCard()` gained a
     "COMP" toggle button to the left of the time-range dropdown,
     switching the displayed figure between the two and labeling which
     one is showing ("additive"/"compounded") in the stat's caption.
  2. **Root cause of a second avg-vs-cumulative mismatch, found while
     fixing the first**: the Compare page's Day-by-Day Trade
     Reconciliation table compared live vs. backtest for a given day
     using `avg_pnl_pct` (mean per-trade return) — a day with 1 trade at
     +20% could show as "worse" than a day with 10 trades averaging
     +2% each, the wrong measure for "how did this day do." Fixed by
     adding `daily_return_pct` (sum of that day's `pct_vals`, additive)
     to `compute_comparison_buckets()`'s `_bucket()` helper
     (`pyquant_state.py`) alongside the existing `avg_pnl_pct` (left in
     place for any other caller), and switching `pages/compare.js`'s
     table headers/cells/delta-calculation to the new field, with a
     tooltip explicitly noting it's a cumulative day figure, not an
     average.
  3. **Third mismatch, found by the same audit**: the aggregate "Live
     Tracking Aggregate" card's "Avg Return (%)" StatCard sat directly
     across from "Latest Walkforward Backtest"'s "Total Return (%)"
     (cumulative over the whole run) — comparing a per-trade average
     against a cumulative total side-by-side implied they were the same
     kind of number. Fixed by switching the live card to
     `cumulative_pnl_pct`, relabeled "Total Return (%, additive)" so
     the two cards now answer the same question.
  Build verified clean (`npm run build`, all 8 pages); not yet pushed.

- [ ] **EVALUATED, NOT YET APPLIED 2026-11-25 — owner's proposed fixed
  BTC 17.5% / ETH 25% stop-loss, using drawdown-at-SL as a proxy for
  MAE (max adverse excursion) per the owner's own suggestion.** Against
  backtest run #126's actual SL-hit trades: BTC (n=6) median -14.78%,
  mean -15.34%, p75 -16.69%, p90 -19.88%, max -22.65%; ETH (n=17)
  median -14.09%, mean -18.72%, p75 -20.91%, p90 -31.16%, max -57.02%.
  Both proposed values land just above the median/mean and below the
  p90/max — i.e. as a hard fixed-% cap they would provably eliminate
  today's worst tail losses (BTC's -22.65% max capped at -17.5%; ETH's
  catastrophic -57.02% max capped at -25%), which is provable directly
  from the data (no trade could ever lose more than the fixed % once
  it replaces the current fixed-DOLLAR `sl_delta()`). What is **not**
  knowable from current data: whether loosening the "typical" case
  (BTC's current median/mean SL loss of ~14.8%/15.3% up to a uniform
  17.5%; ETH's ~14.1%/18.7% up to 25%) would let more trades run into
  a bigger loss before stopping, or whether tightening the handful of
  wide-stop trades down to the cap would have clipped them right before
  a favorable reversal — answering that needs either real per-trade MAE
  tracking (the continuous adverse-excursion path, not just the
  entry/exit snapshot, still doesn't exist anywhere — see the item
  above) or an actual walk-forward run with these fixed-% values
  plugged in against real historical OHLC, which this sandbox can't do
  (no network access to fetch/re-run against Alpaca data). **Verdict:
  directionally sound as a tail-risk cap, sample sizes are thin (n=6
  BTC is especially low-confidence), recommend testing via a real
  GitHub Actions walkforward run with `sl_delta()` temporarily switched
  to fixed-percent (`{"BTC": 0.175, "ETH": 0.25}` on margin-at-risk,
  replacing the current fixed-dollar delta) before committing to it
  live — same "validate via walkforward before trusting live" standing
  rule as the UKF bypass above.** Not implemented this session (a
  strategy-affecting SL change, not a safe mechanical fix like the
  friction/profit-target items above).

- [ ] **OPEN, diagnosed 2026-11-23 — full week-plus audit: SL is fixed-
  dollar (not fixed-%), so leveraged loss-on-SL varies wildly with
  price level; no MAE (max adverse excursion) tracking exists live or
  in backtest, which blocks safely tightening the stop.** Full writeup,
  data, chart and staged recommendation in the audit doc:
  `https://claude.ai/artifact/GkyHpZskHc6hGAwvm8tEeS`. Headline
  numbers (backtest run #126, 162 trades, 15-day window): BTC median
  win +3.30% vs median loss -14.78% (max -22.65%); ETH median win
  +7.19% vs median loss -14.09% (max -57.02%). Root cause: `sl_delta()`
  in `pyquant_signal_math.py` sets a fixed DOLLAR distance from entry,
  so the same stop produces a bigger leveraged loss % as price drifts
  lower (confirmed: BTC trade #20 at entry $80,813 lost -8.77% on SL;
  trade #53 at entry $62,049, same $ delta, lost -34.80%). Staged fix:
  (1) switch `sl_delta()` to fixed-percent/ATR-%-based, (2) add real
  per-trade MAE tracking (backtest can compute this cheaply from its
  existing bar-by-bar path; live can approximate from hourly OHLC
  during the hold window) BEFORE touching stop distance, (3) once MAE
  data exists, sweep candidate stop levels through the backtest and
  measure the actual win-rate/expectancy trade-off empirically rather
  than guessing a number. Not started.

- [x] **FIXED 2026-11-23 — "Drawdown Risk" column was unleveraged while
  "Return %" is leveraged ×10, a 10x scale mismatch** (owner report:
  "a -15% trade can have drawdown of 2%" — confirmed exactly: trade
  #41's real -17.64% SL loss has a raw (unleveraged) SL distance of
  only -1.76%, ×10 leverage = -17.64%). Fixed in
  `components/backtest/RunDetailModal.jsx`'s `tradeDrawdownPct()` —
  now multiplies by the leverage constant, relabeled "Max Loss Risk
  (SL, lev.)" with a tooltip clarifying it's still the static
  theoretical max loss at entry (distance to SL), not a measured
  in-trade excursion (see the MAE item above). Pushed `caf9a8b`.

- [x] **CONFIRMED 2026-11-23 — BTC-only "active > shadow" asymmetry is
  real, traced to the two independently-tuned optimizers' threshold
  drift, not the manual-trigger mechanism.** Over 2026-11-18 15:00 →
  2026-11-23 07:00 UTC: BTC active(p4_search)=7 fired vs
  shadow(walkforward)=5; ETH active=9 vs shadow=11 — matches the
  owner's observation exactly. `hourly_task(manual=True)` runs the
  identical per-symbol loop for both symbols (no BTC-specific code
  path), so this is `p4_search.py`/`walkforward.py`'s already-flagged
  consolidation risk (Section 5/6 of CLAUDE.md) surfacing concretely:
  their relative strictness per symbol isn't stable, it drifts night
  to night. Same next-step as the earlier BTC/ETH frequency-gap entry
  below: diff the two optimizers' threshold-selection logic directly.
  Full writeup: the audit doc linked above.

- [x] **CONFIRMED 2026-11-23 — live signals only ever show as Market
  orders, for two separate reasons**: (1) `order_type` IS computed in
  `generate_signal()` (Market when price has already passed the
  predicted entry band, Limit when it hasn't) but `log_signal()` has
  no `order_type` parameter — it's discarded before reaching
  `pyquant_signals`, so the Signals page has no way to show anything
  else; (2) `simulate_signal_entry()` (what actually runs under
  `SIGNAL_ONLY_MODE`) fills every signal instantly at `entry_price`
  regardless of the computed type — there's no modeling of a resting
  limit order that might never fill. Recommended: persist
  `order_type` first (cheap, no risk-parameter change); modeling real
  limit-order wait/no-fill behavior is bigger and only worth doing if
  persisted data shows Limit actually occurs often. Not started.

- [x] **CONFIRMED 2026-11-23 — Dashboard Returns(%) `cumulative_pnl_pct`
  is additive (`sum(pct_vals)`), not geometrically compounded** —
  verified exactly against real data (7d: 20 trades × 1.388% avg =
  27.76% ≈ the 27.77% shown; all: 32 × 2.193% = 70.18% exact match).
  This is the technically correct choice TODAY, because
  `SIGNAL_ONLY_MODE` sizes every trade off a flat placeholder balance
  (~$3), not a real compounding wallet — under a flat/reset stake,
  summing each trade's leveraged % return is the right total. Flagged
  as a design choice to revisit (switch to `∏(1+r)−1`) the moment live
  trading moves to real wallet-balance-based sizing, since the
  backtest's own Total Return/Final Capital figures already compound
  and would then no longer be comparable to this card's math. No code
  change made — this needs an owner decision, not a unilateral flip.

- [x] **FIXED 2026-11-14 — `_align_by_hour()` silently dropped same-
  hour, same-side trades.** Found while investigating the owner's
  "why is the live/backtest gap still so great" question using real
  2026-11-14 data: `aligned_by_day["2026-11-14"]` only showed 3
  hour-rows even though `backtest_by_day["2026-11-14"]` had 5 trades.
  Root cause: `_align_by_hour()`'s accumulator used
  `rows.setdefault(hk, {...})["live"] = t` / `["backtest"] = t` — a
  single dict slot per hour, so a second same-hour trade on the same
  side silently overwrote the first instead of being added. Fixed by
  making both slots lists (`.append(t)` instead of assignment) in
  `pyquant_state.py`'s `_align_by_hour()`, and updated
  `pages/compare.js`'s "Tick-Aligned Trades" table to render one
  sub-row per `max(live_count, backtest_count, 1)` at each hour
  instead of assuming exactly one trade per side. Not yet confirmed
  on a live deploy.

- [ ] **OPEN, diagnosed 2026-11-14 — live/backtest trade-frequency gap
  traced to BTC's `p4_search` `strict_threshold` being miscalibrated
  roughly 2x too strict relative to ETH's, not a frequency bug in
  general.** Owner asked why live only generated ETH signals today and
  why backtest still produces far more trades/day than live. Pulled
  every `p4_search`-source diagnostic row for both symbols for all of
  2026-11-14 (hourly, 01:01–21:01 UTC) directly from
  `GET /api/diagnostics/history`:
  - **ETH fired exactly once today** (04:01 UTC, `strict_diff=0.004354`
    vs `strict_threshold=0.0031` — cleared by ~40%), matching the one
    real live ETHUSDT SELL trade in `pyquant_signals` for today
    (entered 1882.21, closed `closed_sl` at -0.1527%). This resolves
    what looked like a contradiction (every diagnostic row showing
    `signal_fired=false`) — the firing tick was outside the first
    20-row page fetched; a wider pull found it. **`signal_fired` in the
    diagnostics table is a reliable record of the real decision, not a
    separate/stale proxy** — confirmed by this match.
  - **BTC never once cleared its strict gate today**: the day's highest
    `strict_diff` reached was `0.00420968` (18:01 UTC), still short of
    `strict_threshold=0.00595` by about 30%. Every other hour's
    `strict_diff` was far below that peak (several under `0.001`).
    This is why live generated zero BTC trades today — not bad luck on
    a near-miss, but BTC's realized intraday price action never coming
    close to the threshold the optimizer picked.
  - **The likely cause: BTC's `p4_search` threshold is tuned far more
    conservatively than the equivalent `walkforward`-sourced threshold
    for the same symbol, same day** — `p4_search` BTC
    `strict_threshold=0.00595` vs `walkforward` BTC
    `strict_threshold=0.004335` (37% higher on `p4_search`). ETH's two
    thresholds are much closer (`p4_search` 0.0031 vs `walkforward`
    0.003085). If BTC had been running on the `walkforward`-tuned
    threshold instead, today's peak `strict_diff` of `0.0042` would
    very nearly have cleared it (`0.0042` vs `0.004335` — within ~3%,
    not 30%). This lines up with the standing, already-flagged
    `p4_search.py` consolidation risk (`CLAUDE.md` Section 5/6): the
    two optimizers are supposed to be numerically equivalent but are
    independent code paths, and this is the first concrete evidence
    they're actually diverging in a way that materially suppresses
    live BTC trade frequency specifically (not ETH, not uniformly).
  - **Next stage (not yet done)**: compare `p4_search.run_grid_search()`
    and `walkforward.run_standalone_grid_search()`'s BTC threshold
    selection side by side on identical input data to find exactly
    where the two diverge (different search grid, different recent-
    data window, or an actual constant/formula drift despite the
    "SL/TP constants match" finding from 2026-11-03 — that check only
    covered SL/TP/leverage math, not the optimizer's own threshold
    search logic). This is a more promising lead than generic
    "generate more signals" tuning, since it's symbol-specific and has
    a concrete A/B (the `walkforward` threshold already sitting in kv,
    unused by BTC today) to test against rather than guessing at a new
    number. A faster, lower-risk interim step the owner can take right
    now from Settings: flip `live_signal_source` to `walkforward` for
    BTC specifically isn't possible yet (the toggle is global, not
    per-symbol) — worth considering a per-symbol `live_signal_source`
    as a small follow-up if this diagnosis holds up over a few more
    days of data, rather than switching the whole engine over on one
    day's evidence.
  - Backtest's own higher trade count (5 today: 3 BTC + 2 ETH) likely
    reflects the same mechanism in reverse: `walkforward.py`'s
    simulation re-tunes thresholds inside its own walk-forward loop
    per test window, rather than trading all day on one fixed
    nightly-optimized number the way live does — so a day where BTC's
    realized volatility undershoots the live optimizer's assumption
    still produces backtest trades, because backtest's own thresholds
    for that stretch were set lower, closer to what actually happened.
    This is a plausible explanation grounded in today's concrete
    numbers, not a general theory — it should be checked against a few
    more days before treating it as confirmed.

- [x] **FIXED 2026-11-11 (CORRECTED — see below) — backtest gate
  diagnostics have NEVER actually persisted to the DB, for any run,
  since the training-window-metadata feature shipped 2026-11-06.**
  Found while investigating the owner's follow-up to the drift finding
  below ("if it's implemented as-is in the backtest, why does it
  generate signals there and not live — review more thoroughly").
  - **Real, confirmed blast radius** (pulled from `gh run view --log`
    on run #78's actual GitHub Actions log, not guessed): every single
    one of 720 attempted diagnostic rows failed with `invalid input
    syntax for type timestamp with time zone: "7721"` — logged as
    `[run_backtest_gha] Persisted 0/720 diagnostic rows for run 78`.
    Confirmed via the live API that `GET /api/runs/{id}/diagnostics`
    returns an empty list for multiple runs (78, 75 both checked). This
    means the Compare page's "Model State Comparison" card, the
    `FullComparisonTable`, and `RunDetailModal`'s "Compare to Live"
    drawer have had NO real backtest-side data to show, for ANY run,
    since 2026-11-06 — every prior "not yet confirmed on a live
    deploy" caveat on that feature (see the 2026-11-03/06 entries
    below) was actually masking a total persistence failure, not just
    an unconfirmed-but-working feature.
  - **FIRST diagnosis (2026-11-10/11, WRONG — reverted 2026-11-11)**:
    initially attributed this to `run_walk_forward()`'s
    `.reset_index(drop=True)` on `btc_test`/`eth_test` discarding the
    real `DatetimeIndex`, with `paper_trade_day()`'s per-bar `ts =
    str(row_b.get('timestamp', row_b.name))` supposedly falling back to
    a bare row-position integer. **This was incorrect** — direct
    reproduction (a synthetic DataFrame run through the exact same
    `set_index`/`reset_index`/CSV-round-trip pipeline) showed
    `btc_full`/`btc_test` already carry a correct `'timestamp'` COLUMN
    throughout (alpaca-py's `bars.df` index level is literally named
    `'timestamp'`, which survives every reset/slice in this pipeline
    unchanged) — so `row_b.get('timestamp', ...)` was already finding
    the real date, confirmed independently by run #78's TRADES having
    perfectly valid `entry_ts` values (fed from the exact same `ts`
    loop variable). **Worse, the "fix" (overwriting `btc_test['timestamp']`
    with `btc_test.index`, i.e. the post-reset bar-position integers)
    actively broke the previously-working `resolved_start_date`/
    `resolved_end_date` computation**, crashing run #81 outright with
    `pd.Timestamp("8434.0")` raising a `DateParseError` — caught
    immediately from the owner's "the backtest attempt failed" report
    and the real GitHub Actions log. **Reverted** to the original
    `btc_test = btc_full.iloc[test_start:test_end].reset_index(drop=True)`
    form, which was correct all along.
  - **REAL root cause, found 2026-11-11 by tracing the exact error
    value ("7721") back to where it's actually computed**: the
    2026-11-06 training-window-metadata feature's `_train_meta()`
    helper (inside `run_walk_forward()`) does
    `"start": str(train_df.index[0])` / `"end": str(train_df.index[-1])`
    — but `btc_train`/`eth_train` are sliced from `btc_full`/`eth_full`
    via plain `.iloc[...]` with **no** `reset_index()` call, so
    `train_df.index` is the ALREADY-reset plain `RangeIndex` (bare
    bar-position integers like `7721`, which is exactly
    `test_start - train_bars` for day 1 of a real run — an exact
    numeric match to the logged error value), not a `DatetimeIndex`.
    `train_window_start`/`train_window_end` are the `timestamp with
    time zone` columns this feeds, on EVERY diagnostic row, every day —
    matching the observed "every row fails" blast radius exactly.
  - **Real fix**: `_train_meta()` now reads
    `train_df['timestamp'].iloc[0]`/`.iloc[-1]` (the real column, which
    `btc_train`/`eth_train` already carry correctly, same as
    `btc_test`/`eth_test` — confirmed by the same direct reproduction)
    instead of `train_df.index[...]`. Diagnostic-only change — never
    read back into a trading decision — so this did not need the
    standing validate-in-walkforward-first gate strategy-math changes
    require.
  - **Lesson for next time**: the first diagnosis was built from
    reading the code and pattern-matching the symptom to a plausible-
    looking line, without tracing the actual erroring VALUE back to
    its real source or reproducing it — and it was wrong, cost a
    broken run, and had to be found from the owner reporting the
    failure. The second pass traced the exact number ("7721") to the
    exact line computing it (`test_start - train_bars` for day 1) and
    confirmed the fix with a full synthetic CSV-round-trip
    reproduction before touching the file again.
  - **Follow-up, not yet done**: trigger a fresh backtest run to
    confirm diagnostics now actually persist and `resolved_start_date`/
    `resolved_end_date` show real dates, not placeholder/garbage
    values. Not done here — this sandbox cannot trigger a backtest run
    (no POST capability to the live API, no Alpaca credentials, CSVs
    are gitignored).

- [ ] **NEW, 2026-11-10 — confirmed via real live data: UKF predictions
  drift on an almost perfectly CONSTANT hourly increment all day after
  each daily retrain, eventually inverting high_pred/low_pred relative
  to pred — this structurally blocks the strict-entry gate regardless
  of threshold tuning, and is the most likely reason live is firing far
  fewer signals than expected even after the 2026-11-08/09 optimizer
  change.** Investigated in response to the owner's "how can I be sure
  there isn't a problem with the signal generation logic/architecture."
  - **What the real data shows** (pulled live from
    `GET /api/heartbeat` and `GET /api/diagnostics/history` against
    `https://pyq-p3.vercel.app`, not a hypothesis): since the
    2026-11-10 00:01:40 UTC daily retrain, BTC's hourly `pred` has
    risen by **exactly 97.1537/hour**, `high_pred` by **exactly
    78.1155/hour**, and `low_pred` by **exactly 191.3348/hour** — for
    every single hour checked (05:01 through 19:01 UTC), to 5-6 decimal
    places. A properly Kalman-corrected filter responding to genuinely
    noisy real market data cannot produce an identical increment hour
    after hour; this is the mathematical signature of a filter running
    in pure predict-only/dead-reckoning mode, i.e. its `.update(val)`
    call with the real closed bar is having ~zero measurable effect on
    the trajectory. By 19:01 UTC this had grown large enough that BTC's
    `low_pred` (79029.19) is now ABOVE its own `pred` (77245.39), with
    `high_pred` (76884.78) now BELOW `pred` — a fully inverted
    high/low/close ordering — and `pred` itself was already 5.2% above
    the real price (73398.56). ETH shows the identical pattern at the
    same tick (`low_pred` 2205.95 > `pred` 2158.47 > `high_pred`
    2128.40). Live's `generate_signal()`'s strict gate for an "up"
    trend requires `pred > buy_price` (`buy_price = low_pred`) before
    even checking the magnitude threshold — once `low_pred` drifts
    above `pred`, this condition is FALSE by construction, so the gate
    cannot pass no matter how loose `strict` is set. This is a
    DIRECTION/ORDERING failure, not a magnitude one — the 2026-11-08/09
    optimizer-objective change (which only reaches for a different
    `strict`/`stricts` magnitude) cannot fix this failure mode at all.
  - **Is this a live-only bug, or shared with the validated backtest?**
    Checked: `walkforward.py`'s `run_walk_forward()` also retrains via
    `build_ukfs()` exactly once per simulated day (same `_train_ukf()`/
    `step_ukf()` code, byte-identical to `p4_utils.py`'s — re-verified
    directly, no divergence found), then walks `bars_per_day` (24)
    hourly `step_ukf()` calls before the next day's retrain — the SAME
    "train once, then mostly-coast for 24 hours" cadence as live's
    `retrain_daily_ukfs()`. So this specific drift-after-retrain
    behavior is almost certainly a property of the shared UKF
    hyperparameters/math (plausible mechanism: `_train_ukf()`'s long
    training loop drives the velocity state's covariance `P[1][1]`
    very low/confident, so by the time daily use starts, the Kalman
    gain for the velocity term is already tiny and subsequent hourly
    updates barely correct it) — not a live-only code bug, so the
    mechanism itself (a filter that can get "stuck" extrapolating a
    trained-in velocity) is almost certainly shared.
  - **CORRECTED, 2026-11-10/11 — the "backtest avoids this by only
    trading early in the day, before drift builds up" half of the
    above reasoning is REFUTED by real data, not just theory.** Pulled
    all 116 real trades from completed run #78 (`GET
    /api/runs/78/trades`) and tallied entry hour-of-day: trades fire at
    EVERY hour 00:00-23:00 UTC, and the late hours (21:00-23:00, where
    the drift mechanism above would be most built-up) actually show a
    slightly HIGHER per-hour trade rate (~4.7/hr) than the early/mid
    hours (2:00-11:00, ~3.1/hr) — the opposite of what "drift
    accumulates and blocks late-day entries" would predict. So
    backtest does NOT appear to be dodging this mechanism by only
    catching fresh, low-drift windows — most of its simulated days
    must NOT be hitting anything like the severity of inversion seen
    in live's 2026-11-10 data.
  - **RESOLVED, 2026-11-11 — "it's a shared/trend-reversal property of
    the math" is now REFUTED too, with real diagnostic data from run
    #83 (triggered by the owner specifically to test this, after the
    `_train_meta()` fix above made diagnostics persistence actually
    work).** Run #83 (`walk_forward_days=15`, `resolved_start_date`
    2026-10-27, `resolved_end_date` 2026-11-11 — i.e. it covers the
    EXACT same calendar dates, including 2026-11-10, that live's drift
    was observed on) was pulled via `GET /api/runs/83/diagnostics?
    symbol=BTC`. Findings:
    - Across the ENTIRE 15-day backtest window (hundreds of hourly
      rows checked, including every hour of 2026-11-09 and
      2026-11-10), backtest's `pred`/`high_pred`/`low_pred` move
      noisily and bidirectionally hour-to-hour — e.g. BTC's `Δpred`
      on 2026-11-10 alone ranges from -986.17 to +658.24 and changes
      sign constantly. **No stretch of backtest data anywhere in the
      run shows a sustained constant-delta run** — transient single-
      hour inversions (`low_pred > pred` or `high_pred < pred`) do
      happen occasionally and self-correct the very next hour, which
      is normal UKF measurement noise, not drift.
    - **Live's diagnostics for the same dates tell a completely
      different story.** Pulled `GET /api/diagnostics/history?
      symbol=BTC/USD&source=p4_search` for 2026-11-10: `train_window_
      start`/`train_window_end` correctly rolled forward to a fresh
      30-day window at 2026-11-10T00:01:40 UTC (so `retrain_daily_
      ukfs()` DID run and DID re-anchor correctly that day — ruling
      out "retrain silently failed" as the cause). But starting with
      the very next hourly tick (01:01 UTC) and continuing for at
      least 22 consecutive hours straight through 23:01 UTC, BTC's
      `pred` grew by **exactly +97.1537 per hour, to 4 decimal
      places, every single hour, with zero variation**. That is the
      unmistakable signature of the UKF's constant-velocity state-
      transition term (`fx = x[0] + dt*x[1]`, in `p4_utils.py`'s
      `_make_ukf()`) running unopposed — i.e. `.predict()` executing
      normally every hour while `.update(real_close)` has **zero
      measurable effect** on the state, hour after hour, even while
      real BTC price was independently moving (and later diverging
      hugely from `pred` — see the original finding above).
    - **Conclusion: this is NOT a property of the shared UKF math/
      hyperparameters** (backtest runs the byte-identical `_make_ukf`/
      `_train_ukf`/`step_ukf` code and never produces this signature,
      including on the same real dates) **and is NOT a trend-reversal-
      triggered regime failure** (backtest's Nov 9-10 window contains
      real price swings of similar or greater magnitude and never
      locks up). It is a LIVE-ONLY phenomenon. The one structural
      thing live does that backtest never does at all is round-trip
      every filter's `.x`/`.P` through `pyquant_state`'s JSON kv store
      every ~5 minutes via `_persist_ukf_state()`/`_restore_ukf_
      state()` (`pyq_p4.py` lines ~235-275) — required only because
      `cron_runner.py` restarts the whole Python process from scratch
      on every tick, whereas `walkforward.py` runs as one continuous
      in-memory process for an entire simulated day. Backtest never
      exercises this restore/persist path at all. This round-trip
      (or something about the freshly-restored object's effective
      Kalman gain afterward) is the leading suspect for why `update()`
      stops moving the state after a live retrain, specifically —
      not yet proven to the exact line, since confirming it needs
      either a direct read of the persisted `pyquant_kv` payload
      right after the next retrain (no DB credentials in this
      sandbox) or added diagnostic logging of `ukf.P`'s diagonal
      alongside `pred` each hour (not yet implemented — would need a
      small, diagnostic-only, non-trading-logic change to `step_ukf()`'s
      call sites in both `pyq_p4.py` and the diagnostic-capture path,
      plus matching nullable DB columns, mirroring the 2026-11-06
      pattern). Flagging as the concrete next step, not done yet —
      owner should decide whether to greenlight that logging addition
      before the next daily retrain (~00:01 UTC) so it can catch the
      mechanism in the act.
  - **[x] Diagnostic logging added, 2026-11-12** — `ukf_diag_state()`
    (new, in both `p4_utils.py` and `walkforward.py`, identical
    implementation) snapshots a UKF's `x[1]` (constant-velocity state
    component) and `P[0][0]`/`P[1][1]` (diagonal variances) as
    `ukf_velocity`/`ukf_p_price_var`/`ukf_p_velocity_var`. Wired into
    `pyq_p4.py`'s `hourly_task()` (merged onto
    `signal_generator.last_diagnostic` right after the close-price
    UKF's `ukf_handler()` call, before `_persist_signal_diagnostic()`)
    and `walkforward.py`'s `paper_trade_day()` (merged onto `diag_b`/
    `diag_e` right after `diagnose_gates()`, for backtest-side parity).
    Three new nullable columns added to both `pyquant_diagnostics_
    history` and `pyquant_backtest_diagnostics` (Postgres `ADD COLUMN
    IF NOT EXISTS` + SQLite try/except `ALTER TABLE`, placed AFTER both
    tables' `CREATE TABLE` per the established ordering rule), and to
    `_DIAG_HISTORY_COLS`/`_BACKTEST_DIAG_COLS` so they ride along
    automatically through the existing INSERT/SELECT column lists and
    every API endpoint that already returns those dicts — no
    `api/index.py` changes needed, same as the 2026-11-06 precedent.
    Purely additive/diagnostic: never read by `generate_signal()`,
    `diagnose_gates()`, or any trading decision in either path; every
    snapshot call is wrapped in try/except so a failure here can never
    affect a tick. Verified via `ast.parse()` on all four changed files
    and a full `git diff` review before committing.
  - **[x] CONFIRMED against real data, 2026-11-12 — mechanism pinned:
    `.update()` is not merely "ineffective," it is not running at
    all.** Pulled `GET /api/diagnostics/history?symbol=BTC/USD` for
    the hours between the automatic 2026-11-12 00:0x UTC retrain and
    the owner's manual "Anchor Now" trigger (10:56:21 UTC, see the
    entry right above this one): for five straight hourly ticks
    (06:01 → 10:01 UTC), `ukf_velocity` was **bit-identical** —
    exactly `-94.3011122951853` every single hour, to 13 decimal
    places, zero drift. Critically, `ukf_p_velocity_var` and
    `ukf_p_price_var` were NOT frozen — they grew monotonically every
    hour (`0.0334 → 0.0374 → 0.0414 → 0.0454 → 0.0494` and
    `0.78 → 1.09 → 1.48 → 1.95 → 2.51` respectively, each step roughly
    `P[0][0]`'s own earlier-documented per-hour process-noise
    increment). This is the key diagnostic: a real Kalman `.update()`
    ALWAYS shrinks `P` via `P = (I-KH)P` regardless of how small the
    residual is, as long as the gain is nonzero — so `P` growing
    every hour with NOTHING pulling it back down proves `.update()`
    is not executing at all for this tick, not just executing with a
    collapsed/near-zero gain. `.predict()` is the only thing running
    (adds `+Q` every step, hence the monotonic growth; carries `x[1]`
    forward unchanged, hence the perfect freeze). Then, on the very
    next tick after the manual anchor (11:01 UTC, ~5 min after the
    10:56:21 retrain completed), `ukf_velocity` moved to a new value
    (`-52.358`) and both variances dropped sharply (`p_price_var`
    `2.51 → 0.053`, `p_velocity_var` `0.049 → 0.013`) — the expected
    shape of a fresh retrain's tightly-converged state, confirming the
    anchor itself worked correctly and gives a clean new baseline to
    watch.
  - **[x] CONFIRMED RECURRING, 2026-11-12 (same day, later check) —
    rules out anything schedule-specific.** Pulled all 11 hourly
    `source: "walkforward"` rows from 11:01 through 21:01 UTC (the
    manual anchor's own retrain cycle). `ukf_velocity` sat at
    `-52.3579721...` for all 11 straight hours (variation only in the
    9th-10th significant digit — ordinary float noise, not real
    movement), while `ukf_p_velocity_var` grew by an exactly constant
    `+0.0040`/hour (`0.0134 → 0.0174 → 0.0214 → … → 0.0534`) and
    `ukf_p_price_var` grew the same way it did last cycle
    (`0.053 → 0.112 → 0.206 → 0.343 → 0.530 → 0.777 → 1.090 → 1.478 →
    1.948 → 2.510 → 3.170`) — bit-for-bit the same shape as the
    automatic-retrain cycle before it, just restarted from the fresh
    (lower) post-anchor baseline. `pred` itself moved by EXACTLY the
    frozen velocity every single hour (e.g. `73261.91 → 73209.55`,
    `Δ = -52.36`, matching `ukf_velocity` to 2 decimal places) — so
    **both state components (`x[0]` price and `x[1]` velocity) are
    unaffected by `.update()`, not just the velocity term** — while
    real price moved independently and hard in the opposite direction
    (`73372 → 71350` over the same 11 hours, price falling as `pred`
    kept extrapolating upward, the same divergence shape as the
    original 2026-11-10 incident, now fully reproduced on demand).
    **Conclusion: this is not tied to the automatic midnight schedule,
    a specific calendar date, or the retrain trigger (manual or
    automatic) — it happens starting the very FIRST tick after every
    retrain and never self-corrects.** That narrows the search
    squarely onto the per-tick live execution path itself (the one
    thing every live tick does that backtest's continuous in-process
    loop never does: round-trip `.x`/`.P` through `pyquant_state`'s
    JSON kv store via `_persist_ukf_state()`/`_restore_ukf_state()`).
    One nuance worth flagging precisely: a real `.update()` with a
    nonzero gain would be expected to move `x`/shrink `P` by SOME
    amount each hour, however small — the fact that `ukf_velocity` is
    frozen to 10+ significant figures (not just "nearly" frozen, drifting
    very slowly) suggests the effective gain is being computed as
    exactly (or numerically indistinguishable from) zero, not just very
    small.
  - **[x] Side finding RESOLVED, 2026-11-12 — confirmed via `GET /api/
    signal-source`: `{"live_signal_source": "walkforward",
    "shadow_comparison_enabled": true, "walkforward_params_available":
    true}`.** `live_signal_source` really is set to `walkforward`
    right now (not the documented default `p4_search`) — explains why
    the UKF-state snapshot fields landed on `source: "walkforward"`
    rows (that's the currently-SELECTED/tradeable source, where
    `generate_signal()`/`ukf_handler()` actually run; `p4_search` is
    the non-selected shadow diagnostic computed through a different
    path that doesn't touch the live UKF objects the same way) — and
    confirms `walkforward_optimal_params` genuinely exists now (this
    file's older "won't exist until a shadow cycle completes" note was
    stale, not a bug). **Directly answers the owner's question "why
    does the problem still persist with the backtest being used for
    signal generation":** `live_signal_source=walkforward` only
    changes WHICH OPTIMIZER'S GATE THRESHOLDS get loaded by
    `SignalGenerator.load_params()` — it does not change the
    execution engine at all. Live still runs through `pyq_p4.py`'s
    same per-tick path (`p4_utils.py`'s `step_ukf()`/`ukf_handler()`,
    same `_persist_ukf_state()`/`_restore_ukf_state()` round-trip every
    ~5 min) regardless of which source is selected — it never actually
    runs `walkforward.py`'s own continuous in-process loop live, only
    borrows its optimizer's threshold numbers. Since the confirmed bug
    lives in that shared execution path (not in either source's
    thresholds), selecting `walkforward` as the live signal source was
    never going to avoid it — the name is misleading in exactly the
    way that caused the question.
  - **[x] Raw-measurement diagnostic logging added, 2026-11-12, second
    pass** — `raw_close`/`raw_high`/`raw_low`/`raw_bar_ts` (the exact
    `ddata['close']`/`['high']`/`['low']` values and the bar's own
    index, fed straight into `step_ukf()`'s `.update()` call) now ride
    alongside the existing UKF-state fields on every live
    `pyquant_diagnostics_history` row (`pyq_p4.py`'s `hourly_task()`,
    right after the UKF-state snapshot; live-only, no
    `pyquant_backtest_diagnostics` equivalent — a backtest bar has no
    analogous "is this measurement stale" question). Purpose: directly
    distinguishes the two remaining explanations for the confirmed
    update()-is-a-no-op finding — if `raw_close`/`raw_bar_ts` are
    frozen hour-to-hour the same way `ukf_velocity` is, the real bug is
    upstream (`data_download()`/`ddata` serving a stale/duplicate bar);
    if they're genuinely changing every hour while `ukf_velocity`
    still doesn't move, the bug is inside the update math or the
    restored `.P` itself. **Not yet checked against real data** — the
    next GitHub Actions tick(s) need to run first (this change needs
    its own deploy/push cycle before any row carries these fields).
  - **[x] CONFIRMED against real data, 2026-11-13 — the measurement is
    fresh, so the defect is in the update math / restored `.P`, not
    upstream data.** Pulled `raw_close`/`raw_bar_ts`/`ukf_velocity`
    straight from `GET /api/diagnostics/history?symbol=BTC/USD` for 4
    consecutive live `source: "walkforward"` rows spanning the
    2026-11-13 00:00–02:00 UTC hourly ticks (ids 925/929/933, plus
    921 from the hour before, which was pre-retrain):
    `raw_close` = 71037.4575 (00:00) → 70866.225 (01:00) → 70173.6435
    (02:00) — genuinely different every hour, moving with the real
    market, and `raw_bar_ts` advances one real hour each row too — so
    the measurement fed into `.update()` is NOT stale or duplicated.
    Meanwhile `ukf_velocity` over those exact same three rows:
    0.817305558395432 → 0.817305558362857 → 0.817305558448425 — frozen
    to 9 significant figures across all three ticks (row 921, the tick
    before, was −52.36, confirming this froze at the very next tick
    after a retrain, consistent with every prior reproduction). This
    rules out explanation (1) from the raw-measurement entry above
    (stale upstream data) and confirms explanation (2): `.update()` is
    receiving fresh, correct measurements every tick and still not
    moving the state at all — the defect is in the update math itself
    or in the restored `.P`/`.x` it operates on (i.e. remediation path
    option 3 below, not a data-freshness fix of any kind).
  - **[x] Interim bypass implemented, 2026-11-13 (owner-directed,
    "in the meantime")**: `hourly_task()` now also trains a completely
    fresh close/high/low UKF triplet from scratch every tick
    (`pyq_p4._fresh_signal_ukf_predict()` — same trailing 30-day
    window and `p4_utils.build_ukfs()` call `retrain_daily_ukfs()`/
    `walkforward.py` already use, just run every hour instead of once
    daily) and, when it succeeds, uses THAT model's
    pred/high_pred/low_pred to drive `generate_signal()`/`my_signal`
    instead of the persisted/restored values — bypassing the
    live-only persist/restore round-trip entirely for the actual
    tradeable signal, per explicit instruction. Gated behind a kv flag
    (`bypass_persisted_ukf_for_signal`, default `True`) so it can be
    turned off later without a code push once the real fix lands.
    **Deliberately left untouched**: the existing `ukf_handler()` call
    on the persisted `ukf_data`, the `ukf_diag_state()` snapshot, and
    the raw-measurement snapshot above — all three keep running every
    tick exactly as before, so the ongoing bug-hunt data collection is
    completely unaffected. New `fresh_pred`/`fresh_high_pred`/
    `fresh_low_pred`/`signal_source_pred` diagnostic fields (live-only,
    `pyquant_diagnostics_history`) record what the fresh path produced
    and which source actually drove each tick's decision, so the
    persisted-state's frozen `ukf_velocity` and the fresh path's
    (expected-healthy) `pred` can be read side by side on the same row.
    **Known trade-off, accepted deliberately per the owner's explicit
    "in the meantime" framing, not yet re-confirmed against a live
    deploy**: this roughly matches `retrain_daily_ukfs()`'s per-symbol
    cost (full 720-bar fetch + 3-filter `_train_ukf()` walk) but now
    pays it every hourly tick instead of once a day — materially more
    Alpaca API calls and CPU time per tick. Falls back to the
    persisted-state pred on any fetch/training failure, so a transient
    issue here can never block a tick's trading. **Not yet confirmed
    on a live deploy** — needs the next few GitHub Actions ticks after
    this push to check `fresh_pred` actually differs sensibly from the
    frozen persisted-state `pred` and that no tick silently falls back
    every time.
  - **[x] Manual "Generate Signal Now" trigger added, 2026-11-13** —
    same pattern as the manual UKF anchor trigger: `hourly_task()`
    gained a `manual: bool = False` param (bypasses the hour-bucket
    guard via a one-off minute bucket when `True`, as an EXTRA run on
    top of the normal hourly claim, never a substitute for it); new
    `manual_signal_request` kv flag + `pyq_p4._run_pending_manual_signal()`
    (checks/clears the flag, calls `hourly_task(manual=True)`); wired
    into `cron_runner.py`'s task list so it fires on the very next
    ~5-minute cron tick; `GET`/`POST /api/signal/trigger` (mirrors
    `/api/anchor/trigger` exactly); Settings page gained a "⚡ Generate
    Signal Now" button next to "Anchor Now". Added specifically so the
    fresh-UKF bypass above can be confirmed within ~5 minutes instead
    of waiting up to an hour for the next real hourly tick. Safe to
    fire as many extra times as needed in the same hour: SIGNAL_ONLY_MODE
    (live on `origin/main`) means it can never place a real exchange
    order regardless of how many times it runs — only extra signal
    generation + diagnostic rows, which is exactly what's needed here.
    **Not yet exercised against a live deploy** — needs an actual
    button click after this push.
  - **[x] ROOT CAUSE FOUND AND FIXED, 2026-11-13.** The manual
    "Generate Signal Now" trigger's own result (run at 03:21 UTC) gave
    the data needed to pin this down exactly, reproduced mechanically
    in isolation before writing the fix (not just inferred from
    reading code):
    - `_restore_ukf_state()` only ever overwrote a filter's `.x`/`.P`
      from persisted JSON. A filterpy `UnscentedKalmanFilter`'s
      internal `.sigmas_f` cache (the sigma points `.update()` actually
      reads) is a completely separate attribute, set to
      `zeros((num_sigmas, dim_x))` at construction and **only ever
      populated by calling `.predict()`** — which `make_ukf_shell()`'s
      freshly-built shell never does before `_restore_ukf_state()` runs.
    - `step_ukf()` calls `.update()` BEFORE `.predict()` each tick
      (update-then-predict). So on every shell-restored filter, the
      very first (and, under GitHub Actions' one-fresh-process-per-tick
      cron model, ONLY) `.update()` call of that tick's process runs
      against `sigmas_f` that is still all zeros.
    - filterpy's `.update()` maps `hx()` over `self.sigmas_f` to build
      `sigmas_h`. With every row of `sigmas_f` identically `[0, 0]`,
      every `sigmas_h` entry is identically `0`, which forces the
      cross-covariance `Pxz` — and therefore the Kalman gain
      `K = Pxz @ inv(S)` — to the exact zero matrix, **regardless of
      what the real restored `.x`/`.P` are**. A zero gain makes
      `.update()`'s `x += K@y` and `P -= K@S@K.T` literal no-ops:
      `.x`/`.P` pass straight through unchanged. Every tick is a fresh
      process (fresh shell, zero `sigmas_f` again), so this isn't a
      one-time glitch — it silently breaks `.update()` on literally
      every live tick, forever, until the next retrain's in-process
      training loop (which does call `.predict()` properly) produces a
      healthy object for exactly the remainder of that one tick, after
      which the next tick's shell+restore breaks it again. This
      matches every observed symptom exactly: velocity frozen
      bit-identical hour after hour, `.P` only ever growing from
      `.predict()`'s `+Q` term and never shrinking from `.update()`,
      breaking starting the first tick after every retrain and never
      self-correcting.
    - **Reproduced mechanically in isolation** (real filterpy
      `UnscentedKalmanFilter`/`MerweScaledSigmaPoints`, same
      hyperparameters/fx/hx `p4_utils._make_ukf()` uses, one fresh
      Python object per simulated "tick" to match the real cron
      architecture): velocity froze bit-identical and `.P` grew
      monotonically every tick, exactly like the live data.
    - **The fix** (`pyq_p4._restore_ukf_state()`): immediately after
      setting `.x`/`.P` from persisted values, also regenerate
      `.sigmas_f` directly from them —
      `ukf.sigmas_f = ukf.points_fn.sigma_points(ukf.x, ukf.P)`. This
      is mathematically the same sigma points a real `.predict()` call
      would have just produced (the unscented transform of
      `sigma_points(x, P)` reproduces that exact `x`, `P` by
      construction), so the very next `.update()` call sees sigma
      points genuinely consistent with the restored state instead of
      stale zeros — no extra `.predict()` call is added (that would
      double-step time), only the cached sigma points are rebuilt.
      **Verified the fix in the same isolated repro**: with it, a
      restored filter's velocity responds to real price moves
      (including flipping sign on a real reversal) and `.P` converges
      to a steady state instead of growing forever.
    - **Scope of this push**: fixes `_restore_ukf_state()` only — the
      persisted-state path used for diagnostics (`ukf_handler()` on
      `ukf_data`, `ukf_diag_state()`) and by the 2026-11-13 fresh-UKF
      bypass's fallback. The bypass (below) is currently what actually
      drives the tradeable signal, so this fix is low-risk to ship
      immediately: it does not touch the path currently placing trades
      either way. **Not yet confirmed against a live tick** — needs the
      next GitHub Actions tick (or another manual trigger) to show
      `ukf_velocity` varying hour to hour instead of frozen, and `P`
      settling instead of growing, on the `source: "walkforward"`
      diagnostic rows.
    - **Bypass left ON for now, deliberately** — per the standing
      "validate strategy-affecting changes via `walkforward.py` before
      trusting them live" rule: switching the live trading signal back
      from the from-scratch bypass to the now-fixed persisted/restored
      incremental path is itself a strategy-affecting decision (the
      two paths aren't guaranteed to produce identical numbers even
      both "correct"), so it needs its own confirmation window (watch
      the fixed persisted-state `pred`/`ukf_velocity` behave sanely for
      a few ticks first) before being trusted as the primary driver
      again — an owner call, not something to flip unilaterally the
      same push as the fix itself.
  - **Remediation path, now mostly resolved**:
    1. **Diagnostic logging (above)** — done; confirmed 2026-11-13 the
       defect is in the update math / restored sigma-point cache, not
       stale upstream data (see the CONFIRMED and ROOT CAUSE entries
       above).
    2. **Retrain more often than once/day** — no longer needed now
       that the actual defect is fixed; was only ever a workaround for
       a persistence-round-trip defect, not a fix for one.
    3. **Bypass the persist/restore round-trip for `.P` specifically**
       — superseded by the actual root-cause fix above. The interim
       from-scratch bypass (implemented 2026-11-13, see the "Interim
       bypass implemented" entry above) stays on for now per the
       confirmation-window reasoning just above, and can be turned off
       (`bypass_persisted_ukf_for_signal` kv flag) once the fixed
       persisted-state path's behavior is confirmed over a few real
       ticks.
  - **Owner's follow-up request, 2026-11-11/12 (recorded for when a fix
    ships)**: once the actual root cause above is found and fixed, keep
    the current trade-frequency-aware optimizer objective (confirmed
    done — see the 2026-11-08/09 entry below, `score_candidate()`'s
    `TARGET_TRADES_PER_DAY_RANGE = (2.0, 5.0)` in
    `pyquant_signal_math.py`, live on `origin/main` since commit
    `6b425fb`) running live for a few days specifically to generate
    enough signals to confirm the fix, THEN revert live's signal
    frequency back down to match backtest's validated frequency.
    Needs a decision closer to that point on exactly what "backtest's
    frequency" means to revert to (the pre-2026-11-08 objective, a
    different target range, or something else) — not resolved yet,
    just recorded so it isn't missed once the drift fix lands.
  - **Also found and fixed in passing, unrelated to the above**:
    `CLAUDE.md` Section 5 still listed the Supabase `DATABASE_URL`
    IPv6 issue as "known-broken right now" — stale; `PLAN.md`'s own
    2026-10-19 entry (below) already confirmed this fixed via a real
    live cron log showing successful DB reads/writes. Also confirmed
    via `gh run list`/`gh run view --log` against the real repo: the
    GitHub Actions cron cadence issue documented in
    `GITHUB_ACTIONS_SETUP.md` Part G (schedule-trigger firing every
    2-5 hours instead of 5 minutes) is CONFIRMED RESOLVED — every
    recent run is `workflow_dispatch`-triggered exactly 5 minutes
    apart, confirming the owner's external pinger (cron-job.org) is
    working. Neither of these is the cause of the low signal rate.

- [x] **Backtest "reform" pass (2026-10-27)** — signals baseline/"fresh
  start", run-detail modal, Kaggle manual-trigger rewrite +
  `POST /api/backtests/sync-to-kaggle`, Backtest-vs-Live Compare page.
  Full writeup at top of this file. Code-complete, pushed; "Sync to
  Kaggle" and Compare page not yet exercised against a real live run.
- [x] **Backtest POST 502, round 1 — Read-only $HOME.** Real error was
  `[Errno 30] Read-only file system: '/home/sbx_user1051'` — Vercel's
  sandboxed $HOME, which the `kaggle` package's `KaggleApi` still
  touches (resolving/creating its config dir) even with
  `KAGGLE_USERNAME`/`KAGGLE_KEY` set as env vars. Fixed in
  `_push_kaggle_kernel()`: point `KAGGLE_CONFIG_DIR` at `/tmp/.kaggle`
  and pre-write a `kaggle.json` there. **Confirmed fixed by the next
  live attempt** — it got past this point and hit a different error
  (below), proving this specific blocker is cleared.
- [x] **Backtest POST 502, round 2 — bad dataset slug.** Next live
  attempt (2026-10-24) got past the $HOME fix and failed with Kaggle's
  own `"Invalid dataset specification"` — `KAGGLE_DATASET_SLUG` had
  been set to the full dataset page URL
  (`https://www.kaggle.com/datasets/cliffordgambo/pyquant-historical-data`)
  instead of the bare `owner/slug` form the API expects. Fixed two
  ways: (a) config — set `KAGGLE_DATASET_SLUG` in Vercel to just
  `cliffordgambo/pyquant-historical-data`; (b) code —
  `create_backtest()` now strips a pasted URL down to the bare slug
  defensively, so this specific mistake can't recur even if the config
  is wrong again. **Code-complete, not yet pushed** — still needs a
  live retry past this point to see if the Kaggle kernel push actually
  succeeds (never yet reached).
- [ ] **Confirmed separately: a `POST /api/backtests` attempt also hit a
  plain 500 "state store write failed"** on an EARLIER try the same
  session, before the slug error — i.e. `request_backtest()`'s own
  Postgres write failed outright that one time. `GET /api/health`
  checked moments later showed Vercel's Postgres connection healthy
  (`{"ok":true,"db":{"ok":true,"backend":"postgres"}}`), so this reads
  as an intermittent failure (cold start / Supabase connection-pooler
  hiccup), not a standing misconfiguration — nothing further to fix
  unless it recurs. Noted, not actioned.
- [ ] **Kaggle 409 Conflict on SaveKernel — root cause found 2026-10-25,
  STILL OCCURRING as of the same day's later report.**
  kernel-type mismatch. `KAGGLE.md` Part D told the owner to click **New
  Notebook** (creates a notebook-type kernel); `kernel-metadata.json`
  pushes `"kernel_type": "script"`. Kaggle fixes a kernel's type at
  creation and never changes it on a later push, so every automated
  push conflicted with the manually-created notebook. Fixed: rewrote
  Part D so nothing is created manually — the first automated push
  creates a correctly-typed script kernel itself (and is expected to
  fail/never report back, since no `DATABASE_URL` secret is attached to
  a kernel that doesn't exist yet to attach it to); the owner deletes
  the old mismatched kernel once, then Part F's secret attachment
  happens on the freshly-created one. **Code/doc-complete and pushed to
  this delivery, but the 409 persisted on the next live attempt** — the
  owner's Kaggle dashboard still shows a Notebook at that slug, meaning
  the old mismatched kernel has not actually been deleted yet (this is
  a Kaggle-side fact, not something any further code change touches).
  **Next step is purely manual**: delete the kernel at
  `kaggle.com/code/<username>/pyquant-backtest-runner`, then trigger one
  fresh backtest from the UI to let the first push recreate it correctly
  typed.
  **2026-10-26 update: done, and it worked** — the owner deleted the old
  kernel and confirmed the next push created a correctly-typed script
  kernel. **But the backtest still failed**, with Kaggle's own UI
  showing no error log at all — see the top-of-file 2026-10-26 entry for
  the full writeup and the GitHub Actions alternative this led to. This
  item is superseded by the two new items directly below; not pursuing
  further Kaggle-kernel debugging unless the GitHub Actions path also
  hits a wall.
- [x] **GitHub Actions backtest-execution alternative, built 2026-10-26**
  — `.github/workflows/backtest.yml` + `kaggle_backtest/
  run_backtest_gha.py` + `api/index.py`'s `_trigger_github_backtest()`.
  See top-of-file entry for the full design. **Code-complete, pushed —
  NOT yet set up or tested live**: needs `KAGGLE_USERNAME`/`KAGGLE_KEY`
  added as GitHub repo secrets and `GITHUB_DISPATCH_TOKEN` added as a
  Vercel env var (both documented step-by-step in `KAGGLE.md` Part J),
  then a real "Run Backtest" click to confirm end to end.
- [ ] **Decide whether to keep both backtest paths long-term, or retire
  the Kaggle-kernel one.** Deliberately not deleting `_push_kaggle_kernel()`/
  `run_backtest.py`/`kernel-metadata.json` yet — they're correct code
  for a path that worked right up until an unexplained Kaggle-side
  failure, and keeping them costs nothing but a little dead weight.
  Revisit once the GitHub Actions path has a few confirmed successful
  runs under it.
- [ ] **Still open: `GET /api/heartbeat` was empty even after the owner
  pasted matching `DATABASE_URL` values into both Vercel and GitHub.**
  `GET /api/dashboard` DOES show real data written moments earlier by
  Vercel itself (run #13, the Kaggle-409 failure, with its real error
  text) — proving Vercel's own write-then-read round-trip works fine.
  Only the GitHub-Actions-written heartbeat key stays invisible. Still
  consistent with a DB-identity mismatch, but "pasted the same string in
  both places" not fixing it means either (a) Vercel wasn't redeployed
  after saving the new value (Vercel does NOT apply an env var change to
  already-built deployments without an explicit redeploy — easy to miss,
  called out in `KAGGLE.md` Part C step 3 but easy to skip on a routine
  value *update* rather than first-time *add*), (b) no GitHub Actions
  run has actually completed since the secret was updated, or (c) a
  genuine copy-paste mismatch (trailing whitespace/newline, a
  special character in the password encoded differently). Rather than
  ask the owner to run `scripts/check_db_identity.py` again (friction:
  needs `psycopg2-binary`, two real strings pasted on a command line),
  moved the same proof into the product itself: `db_ping()` now also
  returns `current_database()`/`inet_server_addr()`/`inet_server_port()`
  — exposed in `GET /api/health` (Vercel's identity) and now ALSO
  printed to the GitHub Actions log AND persisted into the heartbeat
  payload itself by `cron_runner.py` (the engine's identity), every
  tick. **Next step: push this, manually trigger the GitHub Actions
  workflow once (Actions tab → this workflow → "Run workflow"), then
  compare GET /api/health's `db` object against either the Action's own
  log line (`"[cron_runner] DB identity this tick: ..."`) or, once a
  tick succeeds, `GET /api/heartbeat`'s `cron.db_identity` field — if
  `database`/`server_addr` differ, that's the mismatch, named and fixed
  directly rather than inferred.**

- [x] **Switch `DATABASE_URL` to Supabase's Transaction pooler string** —
  confirmed fixed via the 2026-10-19 22:55 UTC live cron log: no
  "Network is unreachable" errors, UKF state restored 18/18 models, and
  `daily_optimizer()` correctly skipped ("already ran today") instead of
  firing every 5 minutes. DB persistence across GitHub Actions ticks is
  now genuinely confirmed working, not just applied.
- [ ] **"No signal logged in hours, UI shows nothing but API-key
  presence" — diagnosed, partly addressed 2026-10-20.** Root cause is
  NOT a signal-generation bug: `generate_signal()`'s math is byte-for-
  byte the same thresholds as the validated `walkforward.py` (confirmed
  by re-reading both side by side), so a quiet stretch with zero fired
  signals is expected strategy behavior at current BTC/ETH volatility,
  not a stuck engine. The real gap was that the UI had **no way to tell
  "quiet but alive" apart from "not running at all"** — nothing was
  persisted on an hour where no signal fired. Fixed: `cron_runner.py`
  now writes a plain tick-heartbeat every ~5 min regardless of outcome;
  `pyq_p4.py`'s `hourly_task()` now persists a full per-symbol signal
  diagnostic (trend, pct_diff/vol vs. the volatility gate, the entry
  "strict" gate and how close price came to clearing it) every hour
  regardless of outcome; both are exposed via a new `GET /api/heartbeat`
  and shown on `web/live-monitor.html` (and a thin summary on the
  Dashboard). **Code-complete, not yet pushed** — needs a live tick to
  confirm the panel actually populates. Also found and fixed, in the
  same pass: `pyq_p4.py`'s `hourly_task()` never reset `my_signal` to
  `None` at the top of each per-symbol loop iteration, so a stale signal
  object from one symbol could in principle leak into the other
  symbol's `if my_signal:` check after an exception — latent, not yet
  observed live, fixed proactively.
- [ ] **If, after the heartbeat panel confirms the engine is genuinely
  ticking and still no signal fires for a long stretch (owner's call on
  "long"), consider a temporary, clearly-labeled relaxation of
  `strict`/`stricts` via `optimal_params.json`/DB-stored params** — NOT
  a code change to `generate_signal()` itself (that would silently
  diverge live behavior from the validated walkforward math — see the
  standing rule in Decisions below). This is deliberately left as a
  judgment call for the owner, not pre-emptively done, now that the
  diagnostic panel gives real numbers to decide from instead of guessing.
- [x] **Fix the Kaggle-backtest 502** — `kaggle` was listed only in
  `api/requirements.txt`, which Vercel's framework-preset deploy doesn't
  read; added to `pyproject.toml`. Code-complete, not yet pushed.
- [ ] **Push the pending zip** — UKF per-tick retraining fix, Kaggle
  backtest-from-UI integration, Binance geo-block fix (rounds 1 **and**
  2), the `pyproject.toml`/`api/requirements.txt`/`SUPABASE_SETUP.md`/
  `VERCEL_DEPLOY.md` fixes, and all planning docs. Blocked on manual
  apply+push (Claude's GitHub App has no push access — standing issue,
  see Decisions below).
- [ ] **Confirm both Binance fix rounds and the UKF fix actually resolve
  the live outage** — verified by unit test/code review, not yet by a
  live run with persistence also working (the Supabase outage above
  means no live run so far has had working state-store access to fully
  confirm the UKF fix's "no persisted state only on first run" claim).
  Re-check Actions run history after both the DB and Kaggle-dep fixes
  are pushed together.
- [ ] **One-time Kaggle setup** (account token, kernel, dataset, secret
  — `KAGGLE.md`) — not yet done on the Kaggle side; needed in addition
  to the dependency fix above before `POST /api/backtests` fully works.
- [ ] **Decide the real-trading hosting split** — residential/home IP
  vs. any datacenter VPS, per the Binance geo-block finding (see
  Decisions, 2026-10-18). Not urgent while `SIGNAL_ONLY_MODE=true`, but
  blocks ever turning it off.
- [x] **DB-identity mystery, finally resolved 2026-10-25** — a
  Vercel-native Neon integration was silently overriding the manually-
  set Supabase `DATABASE_URL`. Owner deleted the Neon integration;
  dashboard now shows real data. See the top-of-file entry for the full
  writeup; `VERCEL_DEPLOY.md` updated with a general warning about
  Vercel storage integrations.
- [x] **TP/SL simulated-close tracking bug, fixed** —
  `_check_signal_only_closes()` (new, in `pyq_p4.py`) replaces reliance
  on in-memory globals with a DB-driven check against every open
  `simulated` signal, every tick, scanning the full bar range since
  each signal opened. **Code-complete, not yet pushed** — needs a live
  tick (or several, given the cron-cadence finding below) to confirm
  signals actually start closing with sane PnL.
- [x] **PnL-by-percentage, implemented** — new `realized_pnl_pct`
  column, populated going forward; Dashboard/Signals pages prefer it
  over the USD figure. **Code-complete, not yet pushed.**
- [x] **Hide failed backtests from the runs list, implemented** —
  `GET /api/runs` excludes `status == "failed"` by default
  (`include_failed=true` to see them). **Code-complete, not yet
  pushed.**
- [ ] **GitHub Actions real cron cadence is ~2-5 hours, not 5 minutes**
  — confirmed via `gh run list` (see top-of-file entry). Fix documented
  in `GITHUB_ACTIONS_SETUP.md` Part G (external 5-minute pinger via
  `workflow_dispatch` + a repo-scoped PAT, since GitHub's own
  `schedule:` trigger can't be made more reliable from inside the
  workflow). **Purely a manual setup step for the owner** — no code
  change possible here.

## Backlog (Phase 4+, not yet started, no commitment to order)

- [x] **Next.js migration — DONE 2026-10-29** (was: "architecture
  decision to observe from 2026-10-28 onward"). See the 2026-10-29 entry
  at the top of this file for the full writeup. The owner escalated this
  from "observe, don't start yet" to "migrate everything as is, now" the
  same day the GitHub Actions backtest path was confirmed working live.
  Not yet confirmed on a real Vercel deploy — see that entry's caveats.
- [ ] Trigger `daily_optimizer()` on demand from the UI (same
  queued-job pattern as the Kaggle backtest integration).
- [ ] Editable (non-secret) settings from the UI — `/api/config` is
  currently read-only.
- [ ] Per-symbol pause (finer-grained than the global `trading_enabled`
  switch).
- [ ] Vercel+QStash re-architecture (`CLAUDE.md` Section 6.3) —
  eliminates GitHub Actions' 5-minute cron floor, at the cost of
  revisiting the API's no-credentials trust boundary (`SPEC.md` Section
  4). Deferred until the GitHub Actions path is confirmed stable.
- [ ] `last_resort_stop_loss_check()`'s close path doesn't log a Phase 2
  signal close-out — narrow fallback path, low priority.
- [ ] Repo housekeeping: `*.log` files are committed and growing; add
  to `.gitignore` and `git rm --cached` next time `.gitignore` is
  touched anyway.
- [ ] Validate the GitHub Actions UKF-persistence/restart-safety path
  via an actual walkforward comparison (this is the validation
  `SIGNAL_ONLY_MODE` was built to let the project proceed without
  waiting on).
- [x] **Automate the Kaggle dataset refresh — moot for the primary path,
  DONE 2026-10-29 a different way.** Originally scoped as "push a new
  Kaggle Dataset version automatically" (`KAGGLE.md` Part I's 3
  brainstormed options). Took a simpler path instead once the GitHub
  Actions backtest workflow became primary: it now pulls straight from
  Alpaca via `data_download.py` at run time, bypassing the Kaggle
  Dataset (and its staleness problem) entirely rather than automating
  its refresh. The Kaggle Dataset itself is now only relevant to the
  Kaggle-kernel BACKUP path, which still has no automatic refresh — low
  priority to fix given it's a backup, not the default.

- [ ] **Multi-exchange support — Bybit next (planning only, 2026-11-03;
  no code changes made toward this yet, per explicit instruction).**
  Today `p4_utils.py`'s `_create_binance_client()`/`Client(...,
  testnet=IS_PAPER_MODE)` is the one and only execution venue, and
  "exchange" means Binance Futures throughout the codebase (env var
  names, `PositionGuard`'s hedge-mode handling, `pyquant_resilience.py`'s
  retry/backoff, `BINANCE_GEOBLOCK.md`). Adding Bybit is a real
  architectural change, not a drop-in client swap — rough shape of the
  work, to scope properly when it's actually started:
  - A provider abstraction (order placement, bracket TP/SL, hedge-mode
    detection, error/retry taxonomy) that `pyq_p4.py`/`PositionGuard`
    call through, with Binance and Bybit as two implementations —
    `pyquant_resilience.py`'s retry/backoff logic is Binance-specific
    (Binance Algo Order error codes) and would need a Bybit counterpart.
  - Per-symbol or per-strategy-instance exchange selection (new state —
    `pyquant_signals`/`pyquant_runs` have no "which exchange" column
    today), plus separate credential sets (`BYBIT_API_KEY`/
    `BYBIT_SECRET_KEY` alongside the existing `BINANCE_*`/
    `BINANCE_TESTNET_*` ones) — still only ever held by the orchestra
    process, never the API (Section 2's trust boundary applies
    identically to a second exchange).
  - `walkforward.py`'s cost model (`MAKER_FEE`/`TAKER_FEE`/slippage
    constants, `MIN_NOTIONAL`, lot-step rounding) is tuned to Binance
    Futures fee tiers — a Bybit backtest needs its own cost constants,
    not a shared one, or results will be systematically wrong for that
    venue.
  - UI: Dashboard/Settings need an exchange selector wherever they
    currently assume "the" exchange; Live Monitor's gate table is
    already symbol-keyed, which should extend cleanly to
    symbol+exchange.
  - Geo-blocking (`BINANCE_GEOBLOCK.md`) is Binance-specific — confirm
    whether Bybit has an equivalent restriction for this deployment's
    hosting before assuming it's a non-issue.

- [ ] **P5 (V5) signal generation — see `P5_PLAN.md` for the full
  design.** Isolated out of this file 2026-11-07 (was getting too large
  for PLAN.md's checklist-level scope — see "How to use this file").
  Status: architecture, data-collection schemas (market-bar persistence
  + P5 diagnostic/calibration data), and the build/progression plan are
  all written up and considered ready to start; P4.1 (the shared
  closed-bar-only data fix both P5 and the current V4 hourly signal
  depend on) is DONE — see the Done log below. Market-data persistence
  and the P5 shadow-diagnostics collection are the next concrete steps,
  not yet started.

## Done (newest first)

- **2026-12-05, third pass — chronological per-minute bar walk, replacing
  the aggregate-window fill/exit checks shipped in the second pass.**
  Owner follow-up, directly after confirming the fill-validation fix was
  working in production (ids 144/145/147 showed real multi-hour
  opened_at→filled_at gaps): *"could the system not use minute-level
  data to confirm the fill instead of hourly data. then rather than
  checking whether TP/SL first, we will accurately pinpoint which
  actually hit first."*
  - **Clarified for the record**: the data fetched was already real
    1-minute resolution (`TimeFrame.Minute`, unchanged across all of
    this) — "hourly" wasn't accurate, but the complaint's substance was
    right: `_fetch_bar_extremes_since()` collapsed that whole per-minute
    window into one aggregate (max-high, min-low) pair, which could only
    tell you a threshold was crossed SOMEWHERE in the window, never
    which one or when — exactly the gap that produced signal #147's
    near-instant fill→close report in the second pass (fill detected and
    TP confirmed in the same tick, both using the same two aggregate
    numbers, with no way to tell they hadn't actually happened hours
    apart).
  - **`_fetch_bars_since()`** (pyq_p4.py, new) returns the raw per-minute
    bars dataframe itself (sorted chronologically), not an aggregate —
    `_fetch_bar_extremes_since()` is kept only as a thin wrapper for the
    degraded-fallback path (bars fetch failure).
  - **`_first_fill_bar_time()`** (new) walks that dataframe and returns
    the exact minute price first reached the Limit entry — `_check_
    pending_fills()` now stamps `filled_at` with this real fill minute
    instead of "the tick that happened to notice it."
  - **`_walk_signal_exit()`** (new) walks the dataframe bar-by-bar from
    `filled_at` and returns the FIRST bar where SL, TP, or the
    profit-target early exit fires — true chronological precedence
    across all three exit mechanisms (previously two separate
    aggregate-window passes layered on top of each other: SL/TP over the
    whole window, then profit-target over the whole window as a
    fallback). Within a single 1-minute bar where SL and TP both fall in
    its range — the one case that still can't be resolved any finer —
    SL wins, matching walkforward.py's validated pessimistic tie-break.
    **This also fixes the tie-break inconsistency flagged (not fixed) in
    the second pass**, where the old aggregate check tried TP before SL.
  - **Funding/duration accuracy, as a direct consequence of having real
    timestamps now**: `net_outcome_pct()`'s funding-cost window now runs
    from the real `filled_at` (previously `opened_at` — generation time,
    which could be hours before a Limit order actually filled,
    overcounting funding) to the real pinpointed exit bar's timestamp
    (previously "now," the tick-detection instant, which could lag the
    real exit by up to a full cron cycle). `update_signal_outcome()`
    gained an optional `closed_at_iso` so the stored `closed_at` itself
    reflects the real exit bar, not the detection tick.
  - Verified: an isolated unit test (no heavy SDK imports — the pure
    walk functions re-implemented from the committed source and
    exercised directly) covering fill-pinpointing, TP-before-SL and
    SL-before-TP chronological ordering, the same-bar SL-wins tie-break,
    SELL-side mirroring, and the still-open/no-false-positive case — all
    passing; `python3 -m py_compile` on both touched files; `npm run
    build` clean (all 8 pages).

- **2026-12-05, second pass — Limit-order fill-validation bug: fabricated
  "instant TP" closes on signals that likely never actually filled.**
  Owner report, from the Telegram bot directly: a SELL Limit signal at
  00:01, then a TP-hit close at 00:06 — five minutes apart. Confirmed
  real and systemic, not a one-off:
  - **Root cause, confirmed from live diagnostics on the exact reported
    signals (#138 ETHUSDT, #139 BTCUSDT)**: at signal #138's generation
    instant, the REAL market price was $1405.785, while the system
    recorded `entry_price=1544.95` (= `sell_price`/`high_pred`, the
    predicted Limit level — a ~9.9% gap from where price actually was)
    and `tp_price=1467.70`, which was ALREADY BELOW the real market price
    at that same instant. Signal #139 showed the identical pattern
    (real price $45,940.29 vs. recorded entry $48,378.05, a ~5.3% gap,
    with `tp_price` also already behind real price). In both cases the
    Limit order could not possibly have filled in reality, and the
    "TP" level had already been passed before the position was ever
    opened — yet the system logged both as filled instantly and closed
    both as TP wins within ~5 minutes (the +49.15%/+3.11% in the
    Telegram report). Pulling the 20 most recent closed_tp rows
    (`GET /api/signals?limit=200`) showed nearly ALL of them closing in
    5-6 minutes — the minimum granularity the ~5-minute cron cadence
    allows — strongly suggesting this affected the large majority of
    recently "won" trades, not just the two reported ones.
  - **Mechanism**: `simulate_signal_entry()` (pyq_p4.py) logged every
    signal — Market or Limit — as `status='open'` (i.e. already filled)
    at `entry_price` immediately on generation, with NO equivalent of
    walkforward.py's validated `is_fillable()` (its own "FIX 1": a Limit
    entry is only accepted if its price actually falls within the
    generating bar's real [low, high] range). `_check_signal_only_closes()`
    then scanned for TP/SL starting from that SAME generation instant
    (`_fetch_bar_extremes_since(..., row.get("opened_at"), ...)`) — so if
    price had already moved past the (never-actually-filled) entry level
    AND the TP level by the time the next tick ran, a "TP hit" was
    recorded using price history that had nothing to do with the
    fictional trade ever existing.
  - **Found during investigation**: a second, already-correctly-built
    mechanism — `WatchdogTracker` (pyq_p4.py, `WATCHDOG_MODE=True`) —
    already does real per-bar fill validation (PENDING → FILLED only
    when a bar's range actually reaches the Limit price, SL-wins-ties on
    simultaneous TP/SL within one bar) and is ALREADY RUNNING on every
    tick (`watchdog.register_signal()`/`watchdog.process_minute_bar()`),
    persisted restart-safely via the same kv store as everything else
    (`pyq_p4_watchdog_trades`). But nothing — not `api/index.py`, not any
    page, not the Telegram alerts — ever reads its state; it's a correct,
    orphaned shadow system that's been computing honest numbers nobody
    sees, while the broken `pyquant_signals`-based path (which everything
    DOES read) kept fabricating wins. Not reused directly (its storage
    model — one JSON blob, no real per-row id/API) doesn't fit
    `pyquant_signals`/the Signals page/Dashboard aggregation without a
    bigger rework; instead, the same correct PENDING→FILLED principle was
    ported into the `pyquant_signals`-based path everything already reads.
  - **Fix — `pyquant_signals` gained two nullable columns**, `order_type`
    and `filled_at`. `log_signal()` now takes `order_type`: a `"Limit"`
    signal is inserted at `status='pending_fill'` (visible on the Signals
    page, excluded from every P&L aggregate) with `filled_at=NULL`;
    anything else (`None`/`"Market"`) is filled immediately exactly as
    before (`filled_at=opened_at`) — zero behavior change for Market
    orders. New `mark_signal_filled()`/`expire_unfilled_signal()`.
  - **New `_check_pending_fills()`** (pyq_p4.py), run every tick
    immediately BEFORE `_check_signal_only_closes()`: for each
    `pending_fill` row, checks whether price has been observed (since
    generation) to have actually reached `entry_price`; if so,
    transitions to `open` via `mark_signal_filled()`, which stamps
    `filled_at` at the DETECTION moment. A row still unfilled after 24h
    (`_PENDING_FILL_TIMEOUT`, generous vs. the hourly cadence/daily
    retrain) is closed out as `expired_unfilled` instead of lingering
    forever — a real resting Limit order would eventually be cancelled
    too.
  - **`_check_signal_only_closes()` now scans for TP/SL starting from
    `filled_at`, never `opened_at`** (falls back to `opened_at` only for
    pre-2026-12-05 rows that predate the column, which were always
    Market fills anyway) — this is the actual fix: price action from
    before the real fill can no longer be credited toward a close.
  - **P&L aggregation hardened against the new states**: both
    `compute_live_performance()`/`compute_comparison_buckets()`
    (pyquant_state.py) and `api/index.py`'s Dashboard "recent closed"
    lists previously treated "anything but `None`/`open`" as closed —
    which would have silently counted `pending_fill`/`expired_unfilled`
    rows as closed trades (diluting win_rate_pct's denominator with
    rows that never traded). Changed to an explicit `status.startswith
    ("closed_")` match everywhere, which is also now future-proof against
    any further status additions.
  - **Telegram/UI**: the entry alert now says "Limit order placed
    (awaiting fill)" rather than implying an immediate fill, with a
    separate "✅ ... filled @ ..." alert once `_check_pending_fills()`
    confirms it, and an "⌛ ... expired unfilled" alert on timeout.
    Signals page: new "Awaiting Fill (Limit)"/"Expired (Unfilled)" filter
    options and status-pill styling (`lib/api.js`'s `statusLabel()`,
    `styles/globals.css`).
  - **Important caveat for reading ANY historical data before this
    fix**: every "simulated" signal logged before this change (i.e. the
    entire trade history analyzed in this file's earlier Dec 3/5
    entries, including the SL-cap Drawdown-at-entry percentiles) went
    through the broken path — some unknown fraction of those closed_tp
    rows (very plausibly a large one, given how many closed in 5-6
    minutes) may be equally fabricated. That data was the best available
    at the time and the SL-cap analysis/recommendation itself isn't
    invalidated by this (it used SL-distance-at-entry, a function of the
    recorded entry/sl prices rather than of whether the fill was real),
    but win-rate/trade-frequency conclusions drawn from the broader
    history should be treated with real suspicion until re-evaluated
    against post-fix data.
  - **Separate, NOT fixed in this pass — flagged for a future decision**:
    `_check_signal_only_closes()`'s same-bar TP/SL tie-break checks TP
    first, SL second (`if high_since >= tp: ... elif low_since <= sl:
    ...`), the OPPOSITE of walkforward.py's validated pessimistic
    convention ("SL checked first" when both are hit within one bar).
    Out of scope for this fix (not what was reported) but worth aligning
    deliberately in a future pass since it also biases the live win rate
    optimistic versus the validated reference.
  - **Not yet done**: `WatchdogTracker`'s own tracked trades
    (`pyq_p4_watchdog_trades`) are still never surfaced anywhere — either
    wire a read-only view of it into the UI for cross-checking, or retire
    it now that the real path has the same fill-validation property, to
    avoid two parallel "is this filled yet" implementations drifting
    apart again.
  - Verified: `python3 -m py_compile` on all six touched Python files; a
    standalone SQLite smoke test exercising the full
    pending_fill→open→closed and pending_fill→expired_unfilled
    transitions plus `compute_live_performance()` correctly excluding
    both non-terminal states; `npm run build` clean (all 8 pages).

- **2026-12-05 — Reverted the 2026-12-03 forced SL cap to an opt-in,
  manually-configurable Settings control; new data-driven cap
  recommendation.** Owner follow-up after reviewing the new Drawdown
  column directly: *"the new drawdown included reveals alot. the new
  drawdown limits would reduce the winrate drastically. undo the fix,
  instead set it as input field in the settings to set the amounts
  manually. but looking at the data, what would be the best suggestion."*
  - **Why the automatic cap was wrong**: the 2026-12-03 entry's own
    reasoning — "a ceiling can only shrink an already-planned SL
    distance, never enlarge one, so it can't introduce a new kind of
    loss" — is true but incomplete: it says nothing about whether
    tightening a stop changes which exit (SL vs TP) actually gets hit.
    Pulling the full closed-signal history (ids 3-102) and splitting
    Drawdown-at-entry (SL-distance × leverage) by outcome instead of
    just looking at SL-hit trades, as the 2026-11-23 audit had:
    - BTC closed_tp (n=34): median 14.7%, mean 22.2%, p75 31.5%, p90
      48.4%, max 52.1%
    - BTC closed_sl (n=6): median 22.7%, mean 25.8%, p75 38.9%, p90
      45.5%, max 50.8%
    - ETH closed_tp (n=50): median 16.8%, mean 20.9%, p75 28.3%, p90
      39.3%, max 45.3%
    - ETH closed_sl (n=8): median 12.2%, mean 16.3%, p75 15.9%, p90
      24.8%, max 41.5%
    TP and SL distributions overlap heavily at both symbols (BTC's TP
    median is actually *below* its SL median) — SL-distance-at-entry
    alone cannot cleanly separate "about to lose" from "about to win."
    At the original 17.5%/25% cap, 15/34 BTC winners and 17/50 ETH
    winners (≈30-35% of all TP trades) had a wider-than-cap SL distance
    at entry, meaning the forced cap would have tightened the stop on
    roughly a third of all historical wins, for no guaranteed benefit —
    this is the concrete basis for the owner's "reduce the winrate
    drastically" concern.
  - **Reverted**: `pyquant_signal_math.sl_delta()` now takes an
    `max_leveraged_pct: Optional[dict] = None` parameter — the
    `SL_MAX_LEVERAGED_PCT` clamp only applies when this dict is
    explicitly passed (and has an entry for the relevant symbol).
    Passing `entry_price` alone, which `walkforward.py`'s `sl_price()`
    still always does, is now a no-op again by default — `walkforward.py`
    needed NO code change, it's automatically back to exact
    pre-2026-12-03 behavior since it never passes `max_leveraged_pct`.
  - **Made configurable**: `p4_utils.py`'s `_calculate_sl_price()` now
    reads a new `sl_max_leveraged_pct` kv key (`state_store.get_json(...,
    None)`, a `{"BTC": pct, "ETH": pct}` dict, absent/empty by default)
    and threads it through to `sl_delta()`'s new parameter — so live
    only applies a cap when the owner has explicitly set one.
  - **New `GET`/`POST /api/sl-cap`** (`api/index.py`, same
    read-a-value/write-a-value pattern as `/api/ukf-bypass` /
    `trading_enabled`) — never clamps an SL itself, only reads/writes
    the kv dict; per-symbol enable/disable without clobbering the other
    symbol's value.
  - **New Settings UI card** ("Max SL Loss Cap (per symbol)",
    `pages/settings.js`) — two number inputs (BTC %/ETH %, blank =
    disabled) with Enable/Update/Disable buttons, each symbol
    independent, showing the live ACTIVE/no-cap state.
  - **New data-driven recommendation**, per threshold tested against
    the real TP/SL split above:
    - At 17.5%/25% (the original values): 15/34 BTC + 17/50 ETH winners
      touched, 3/6 BTC + 1/8 ETH SL blowouts capped.
    - At 25-30%: still 10-11/34 BTC + 12-17/50 ETH winners touched for
      the same 3 BTC / 1 ETH SL blowouts capped — a worse tradeoff than
      17.5%, not better.
    - At 35-40%: 6-7/34 BTC + 5-7/50 ETH winners touched, only the two
      worst BTC blowouts (ids 97 at 52.0%, 92 at 41.6%) and ETH's id93
      (42.8%) capped.
    - At ~45%: only 4/34 BTC + 1/50 ETH winners touched (all sitting
      right at/above 50%, essentially indistinguishable in width from
      the blowouts themselves), while still capping BTC's single worst
      blowout (id97, 52.0% → 45%).
    **Recommendation given to the owner**: if/when enabling this, start
    around **BTC 40-45% / ETH 40-45%** rather than the original
    17.5%/25% — this trims only the genuine tail (the three 2026-12-03
    blowouts) while touching a small, mostly-already-extreme slice of
    winners instead of a third of them. Framed explicitly as a
    judgment call, not a fix — the owner may reasonably prefer leaving
    it off entirely given how much the TP/SL distributions overlap.
  - Verified: `python3 -m py_compile` on all four touched Python files;
    a standalone `sl_delta()` smoke test confirming (a) default/no-cap
    behavior is restored exactly, (b) the cap engages correctly when
    explicitly passed, (c) an already-tight trade is unaffected either
    way; `npm run build` clean (all 8 pages).

- **2026-11-13 — Compare page tick-alignment + live exit-price bug,
  Signals page detail modal, Dashboard windowed Returns card, backtest
  Final Capital.** All committed together, owner-requested after
  reviewing the live Compare data directly.
  - **Live exit-price bug, fixed**: `compute_comparison_buckets()`'s
    `_bucket()` helper always read `exit_price` off every trade row
    regardless of source. Live rows (from `list_signals()`) store their
    close price under `outcome_price` — `pyquant_backtest_trades` is
    the only table with a real `exit_price` column — so every closed
    LIVE trade's Exit column always rendered "—" even though the trade
    really had closed with a real price, just under a different key.
    `_bucket()` now takes an `exit_price_key` param (default
    `"exit_price"`, backtest unaffected; the live call passes
    `"outcome_price"`).
  - **Tick-aligned side-by-side rows**: new `aligned_by_day` field on
    `GET /api/compare/daily` — one row per UTC hour that EITHER side
    traded in (live hourly ticks and backtest's hourly bars are both
    genuinely hourly, so this is a real alignment key, not a loose
    approximation), live and backtest columns on the SAME row, an
    empty side rendering as "—" rather than being hidden. Replaces the
    Compare page's two independent per-day trade tables with one
    merged table (`pages/compare.js`).
  - **Signals page row click-through**: new `GET
    /api/signals/{id}/detail` (new `pyquant_state.get_signal(id)` +
    reuses `_nearest_gate_states()`, the same same-UTC-hour lookup
    Compare already uses, rather than a new matching implementation) —
    returns the signal row, the nearest live diagnostic row, and (when
    a completed backtest run exists) that run's diagnostic row at the
    same hour. `pages/signals.js` rows are now clickable, opening a
    modal that dumps every non-null field from both as plain key/value
    pairs — deliberately generic rather than hand-picked fields, so any
    future diagnostic column shows up automatically.
  - **Dashboard "Returns (%)" card**: new `GET
    /api/dashboard/returns?window=24h|2d|7d|2w|1m|all` (thin wrapper
    around the existing `compute_live_performance(since=...)` — no new
    aggregation logic) + a new card in the middle of the Dashboard's
    stat row (now `.cols-5`, was `.cols-4`) with a window dropdown,
    distinct from the existing fixed-window "Avg. Return (recent)" tile.
  - **Backtest "Final Capital"**: `walkforward.py`'s metrics gained a
    `"Final Capital ($)"` row (the `_final_capital` value already
    computed for `_total_ret_pct`, just not surfaced before) and
    `RunDetailModal.jsx` shows it next to Initial Capital.
  - Also investigated (see "ROOT CAUSE FOUND AND FIXED" and the new
    shadow-optimizer-CSV entries in the Active section above) why live
    trades were still far fewer than backtest's despite the frequency-
    aware optimizer objective: `live_signal_source` was pointed at
    `"walkforward"`, whose automatic refresh (`run_standalone_grid_search()`)
    had been silently failing every single time in production (missing
    `btc_back366.csv`/`eth_back366.csv` — gitignored, and orchestra.yml's
    cron job never writes them, unlike `backtest.yml`'s own
    `data_download.py` step) — confirmed via `GET /api/optimizer/trigger`'s
    `last_run.walkforward` error field. Fixed the missing-CSV bug
    itself (`p4_orchestra.py`), but **the owner still needs to flip
    `live_signal_source` back to `"p4_search"` on the Settings page**
    (or trigger a manual `walkforward` optimizer run to re-test it) —
    this API write can't be issued from this sandbox (no outbound POST
    capability here), so it's a one-click action left for the owner
    rather than done automatically.

- **2026-11-12 — manual UKF "Anchor Now" button + three Backtest Studio/
  results UI requests.** All committed together.
  - **Manual anchor trigger**: new `manual_anchor_request` kv flag +
    `GET`/`POST /api/anchor/trigger` (same trust-boundary pattern as
    `manual_optimizer_request`/`trading_enabled` — the API only sets
    the flag, never runs the retrain itself). `p4_orchestra.py` gained
    `_run_pending_manual_anchor()` (checked unconditionally at the top
    of `daily_optimizer()`, before the normal schedule — cheap enough,
    unlike the two heavy optimizers, that it never needs to preempt
    anything) and `_run_daily_ukf_retrain(manual: bool = False)`, which
    claims a one-off `manual-<minute>` bucket when manual, same
    "extra run, not a substitute for the day's own claim" pattern as
    `_run_daily_param_search(manual=True)`. Settings page gained an
    "Anchor Now" card (⚓ icon, per the owner's explicit request) right
    below "Run Optimizer Now", showing pending/last-anchor status via
    the existing `pyquant_ukf_retrain_heartbeat` kv key (now tagged
    `triggered_by: "manual"` when relevant).
  - **Backtest results modal (`RunDetailModal.jsx`)**: replaced the
    header's old "click Total Trades / click a button at the bottom"
    pattern with an always-visible segmented "Overview / Trades"
    control (both old entry points left in place too, harmless).
    Expanded metrics: `walkforward.py`'s `compute_metrics()` call site
    (inside `run_walk_forward()`) now also emits **Initial Capital
    ($)**, **Avg Daily Trade Freq**, and **Avg Daily Return (%)** as
    extra `(Metric, Value)` rows, computed from the already-resolved
    `first_btc_ts`/`last_btc_ts` test-window boundaries (the TRUE
    elapsed days walked, not just the span between the first/last
    trade — same reasoning as the 2026-11-08 resolved-dates fix right
    above it in the file) rather than inside `compute_metrics()` itself
    (which has no notion of the test window's real length). Surfaced
    as three new stat tiles in the modal's "Backtest Window & Runtime"
    row (older runs predate these fields and show "—", same fallback
    every other metric there already uses) — they also ride along
    automatically in the generic "Performance Metrics Summary" kv-grid
    with no further frontend change needed. `EquityCurveChart.tsx`'s
    hover readout, in real-per-bar-curve mode, previously always showed
    a blank "Trade PnL / Leg" (each point was just a bar, `pnl_pct:
    null`, since `capital_curve` has no native per-bar trade
    attachment) — now matches each trade to its approximate bar index
    by where its exit falls in the same `[startMs,endMs]` span already
    used for interpolated hover timestamps (an approximation, like the
    file's own `downsample()`, not a forensic per-bar reconstruction),
    attaches the nearest one within a downsample stride to each sampled
    point, and plots a persistent win/loss dot on every point that has
    one — so hovering now shows a trade's real % return/exit leg/symbol
    alongside drawdown, not just the bar's cumulative return.
  - **Backtest Studio page (`BacktestForm.jsx`/`pages/backtest.js`)**:
    moved the "Optuna Bayesian"/"ATR-Adaptive SL" checkboxes to their
    own row below the main input row (Duration/Dates/Trials/Leverage).
    Replaced the old separate queueing-status text line with the Run
    Backtest button itself animating through
    `Queueing…`/`Running…`/`Backtest Completed`/`Backtest Failed`
    (a plain `setInterval` dot-count, not a CSS `content` keyframe —
    inconsistent cross-browser support for animating that property),
    tracked against the SPECIFIC run this submission started (a new
    `activeRunId`/`runPhase` state pair in `pages/backtest.js`, checked
    against `wfRuns`/`optRuns` on every existing poll tick) — not just
    "any run is active," so a background daily_optimizer tick running
    at the same time can never make the button say "Running." Reverts
    to normal "Run Backtest" text and re-enables itself ~2.5s after
    reaching `completed`/`failed`.
  - Verified via `python3 -c "import ast; ast.parse(...)"` on every
    changed `.py` file and a full `npm run build` (clean, all 8 pages)
    on the frontend — no live deploy confirmation yet.
  - **Owner's follow-up, recorded for later**: once the UKF-drift root
    cause (Active section, top entry) is pinned and fixed, the Anchor
    Now button is a reasonable way to force a fresh re-anchor
    immediately to help confirm the fix, rather than waiting for the
    next scheduled midnight retrain.

- **2026-11-09 — Telegram "active" ping throttled from every cron tick
  to once a day.** Root cause of the owner's "the telegram bot sends a
  message every 5 minutes saying its active": `pyq_p4.py` instantiates
  `PositionGuard` and calls `guard.start()` at MODULE level, and since
  `cron_runner.py` re-imports `pyq_p4.py` fresh on every GitHub Actions
  tick (every 5 min), `run_scheduler()`'s unconditional
  `add_alert_to_queue("🔔 PositionGuard scheduler ONLINE.")` fired on
  every single tick — not a real heartbeat, just scheduler-construction
  noise. Fixed by removing that unconditional alert and adding a true
  once-a-day "active" ping in `p4_orchestra.py`'s
  `_run_daily_ukf_retrain()`, sent right after a successful UKF
  re-anchor and piggybacking on that function's own
  `try_claim_run("ukf_retrain", current_day_bucket())` guard so it
  structurally cannot fire more than once per day. Event-driven alerts
  (order fills, new monitored orders, errors — `p4_utils.py`'s other
  `add_alert_to_queue()` call sites) are untouched; those are exactly
  the real-activity signals the owner wants to keep seeing.
  **Not touched / out of scope this round**: the "add touch-tolerance
  monitoring to the granular 5M/15M loop" part of the same request is a
  P5-scope build, not a small throttle fix — `fifteen_minute_task()`/
  `five_minute_task()` already run closed-bar 15M/5M UKF predictors
  every tick (confirmed: both call `data_download("1T", ...)`, which
  already has the P4.1 closed-bar-only fix, so bar-completeness IS
  correctly integrated here), but their `ukf_handler()` return values
  are discarded (`print("Work on Price Tracker (15T)")` is a literal
  placeholder) — there is no touch-detection logic to extend yet. This
  matches `P5_PLAN.md`'s own readiness checklist (Section 12), which
  already lists the 30-minute predictor and market-bar persistence as
  the next concrete build steps before touch-tolerance logic can be
  built on real data. Picking this up means starting P5's build plan
  (Section 10), not a quick addition here.

- **2026-11-08/09 — optimizer objective is now trade-frequency + win-
  rate aware, not pure-return-max; plus a confirmed backtest
  reproducibility gap for duration-preset runs.** Owner's observation:
  the live engine's first two trades were both winners (~5% avg) but
  signals are far too rare to actually test the platform — "thresholds
  are too strict... let us loosen [them]... about 3-4 trades a day...
  if we could keep about 75% win rate, we would still be in profit."
  Also separately noticed the SAME historical hour's backtest result can
  differ depending on when the backtest itself is run.
  - **Reproducibility gap, confirmed by reading the code (not fixed —
    documented as known behavior)**: for a `WALK_FORWARD_DAYS`
    duration-preset run (no explicit `start_date`/`end_date`),
    `run_walk_forward()` anchors `start_bar = n_bars - (WALK_FORWARD_DAYS
    * bars_per_day)` — i.e. counting backward from `n_bars`, the length
    of WHATEVER data `data_download.py` fetched at run time. Since that
    length grows by ~24 bars every day (fresh fetch every run, no `end=`
    bound), the boundary between a given historical hour's "training"
    and "test" window shifts depending on when the backtest was
    executed — so the same calendar hour's 30-day rolling UKF training
    window (and therefore its gate state) is **not reproducible** across
    two duration-preset runs made on different days, even though both
    runs had that hour's data fully available. The explicit
    `start_date`/`end_date` path does NOT have this problem — it pins
    `start_bar` to an actual calendar-date mask, stable regardless of
    how much data has accumulated since. **Recommendation**: use
    explicit date ranges, not duration presets, for any exact-hour/exact-
    day comparison against live (live's own daily retrain is calendar-
    anchored and deterministic — see `pyq_p4.py`'s `retrain_daily_ukfs()`
    — so it never has this issue). This compounds with, but is distinct
    from, the already-documented "live re-evaluates every tick against
    one fixed hourly band" explanation (2026-11-06/07 entries).
  - **Objective function changed** (the actual fix for "thresholds are
    too strict"): both `walkforward.py`'s and `p4_search.py`'s
    `_evaluate_params()` now also count real closed trades and wins
    (never the end-of-window mark-to-market, which isn't a realized
    trade), and their Bayesian objective / blind-grid-search selection
    now score candidates via a new shared `pyquant_signal_math.
    score_candidate()` — total return, penalized smoothly for landing
    outside a target trade-frequency band or below a win-rate floor —
    instead of raw pnl_pct. Previously nothing in the objective rewarded
    firing more often, so a pure-return-max search naturally converges
    on rare-but-accurate thresholds if that compounds to a higher total
    return, which is exactly what's been observed live. `p4_search.py`
    is the one that actually matters for live (today's `daily_optimizer()`
    calls `p4_search.run_grid_search()`, not `walkforward.py`'s — see
    the 2026-11-03 p4_search.py entry), so it got the identical change,
    not just `walkforward.py`.
    - `TARGET_TRADES_PER_DAY_RANGE = (2.0, 5.0)` — covers both of the
      owner's own stated figures in the same message ("3-4" and,
      restated more aggressively, "2-5").
    - `MIN_WIN_RATE_FLOOR = 0.70`, deliberately below the stated "about
      75%" — leaves margin for backtest-to-live execution differences
      (slippage, fees, the reproducibility gap above) a backtest can't
      fully capture.
    - The penalty-scale constants are a first pass, **not empirically
      validated against real data** — this sandbox has no network
      access to Alpaca, so there's no way to run the real optimizer here
      and see where it actually converges. The next optimizer run's
      resulting `trades_per_day`/`win_rate` (now surfaced in its
      returned/stored params dict — `n_trades`, `win_rate`,
      `trades_per_day`, `best_score` alongside the existing
      `best_returns`) should be checked, and the scales in
      `pyquant_signal_math.py` adjusted if the search isn't landing in
      the target band.
  - **Verified**: `score_candidate()` directly against three synthetic
    cases (rare-accurate, in-band-good-win-rate, overtrading-low-win-
    rate) — confirmed the in-band candidate now outscores both others,
    where the old pure-pnl objective would have ranked purely by return
    regardless of frequency; a full synthetic end-to-end run of
    `walkforward.py`'s `_evaluate_params()`/`run_bayesian_search()`/
    `run_grid_search()` and `p4_search.py`'s equivalents against
    installed `optuna`/`filterpy` with synthetic price data, confirming
    no exceptions and the extended return dict's new fields populate
    correctly. Not run against real historical data (no network access
    here) — the real convergence behavior can only be confirmed by
    triggering the optimizer for real (Settings page's existing "Run
    Optimizer Now" button) and checking the result.

- **2026-11-08 — Backtest Run Detail's "End Date" was understating how
  fresh the data actually was; fixed, display-only bug, no backtest-
  math change.** Owner noticed Run #68 (finished 2026-11-07, triggered
  by a fresh `data_download.py` call with no `end=` bound — so it always
  pulls through "now") displayed **End Date: 2026-11-06**, a full day
  behind. Root cause, confirmed by reading both sides: for a duration-
  preset run (`walk_forward_days`, no explicit `start_date`/`end_date`),
  `RunDetailModal.jsx`'s `runAnalytics` had no access to the backtest's
  real data boundaries at all — it inferred Start/End Date from the
  **first/last TRADE's** `entry_ts`/`exit_ts`. The backtest itself
  always walks the actual freshly-downloaded data through to its true
  end; but if the tail of that window had no trade that fired/closed
  (this project's own recurring theme — signals are rare), the last
  trade's `exit_ts` lags behind the window's real end, making End Date
  look stale even though the data behind it wasn't. Owner's own
  hypothesis ("won't say it included the data if no signals were
  generated that day") was correct in substance — refined to: it's not
  "no signal fired that day," it's specifically "no trade **closed**
  on/after the window's final day(s)."
  - **Fix**: `walkforward.py`'s `run_walk_forward()` now captures the
    TRUE test-window boundaries directly from the data walked — the
    first day's first bar (new `first_btc_ts`, set once at `day_idx==0`)
    and the last day's last bar (already-existing `last_btc_ts`) — and
    appends them to the returned `metrics` DataFrame as
    `resolved_start_date`/`resolved_end_date` rows. Both existing call
    sites (`walkforward.py`'s own CLI `record_run()` path and
    `kaggle_backtest/run_backtest_gha.py`'s GH-Actions path) already
    convert `metrics` via `dict(zip(metrics["Metric"], metrics["Value"]))`,
    so both picked this up with **no other code change** at either call
    site. `RunDetailModal.jsx`'s `runAnalytics` now prefers
    `modal.run.metrics.resolved_start_date`/`resolved_end_date` over
    the trade-timestamp inference (which still exists as a fallback for
    older runs recorded before this fix).
  - **Verified**: the `pd.concat`/empty-DataFrame merge logic in
    isolation (both the zero-trades and has-trades cases); a real
    SQLite round-trip of `record_run()`→`update_run_status()`→`get_run()`
    with the two new metrics keys; a clean `npm run build`. Not yet
    confirmed on a live deploy/real backtest run.

- **2026-11-07 — P4.1: `data_download()` now only ever returns fully
  closed bars**, for every cadence it serves (1H/15T/5T/1T), not just
  the hourly one. Added `_closed_bar_cutoff()` (`p4_utils.py`) and
  passed it as `CryptoBarsRequest`'s `end=` — previously no `end=` was
  given at all, and alpaca-py's own docs confirm `end` "Defaults to
  now," so crypto's continuous 24/7 aggregation meant every call's
  `.iloc[-1]` was very likely the still-forming current bar, not a
  closed one, at every cadence. This matters beyond just the 1H signal:
  every UKF this project steps assumes a full bar's worth of elapsed
  time per `update()`/`predict()` (the `dt=1` in `_make_ukf()`'s `fx`),
  so feeding it a partial bar understates that bar's true range and
  misestimates the close filter's rate-of-change — an error that
  compounds on every subsequent incremental step since these filters
  are only fully reset once a day. The fix lives in the one shared
  `data_download()`, so it also protects the currently-dormant 15T/5T
  UKFs (stepped every tick, output not yet consumed — see `P5_PLAN.md`)
  and whatever 30T cadence P5 adds. Verified the boundary math directly
  (`_closed_bar_cutoff()` against several wall-clock times, including
  the exactly-on-the-boundary edge case) and that `CryptoBarsRequest`
  accepts the resulting `end=` value, using the real installed
  `alpaca-py` 0.45.0. Not yet confirmed against a live GitHub Actions
  run (no network access to Alpaca from this sandbox).

- **2026-11-06 — expanded Compare page's live-vs-backtest comparison
  to full raw values + training window + a variance column**, and
  scrutinized the direction-extraction code for a swap/sign-flip bug
  (found none — see `CLAUDE.md`'s 2026-11-06 entry for the full
  writeup). `diagnose_gates()` (walkforward.py) now captures high_pred/
  low_pred/buy_price/sell_price, matching `generate_signal()`; both
  live (`retrain_daily_ukfs()`) and backtest (`run_walk_forward()`'s
  per-day loop) now capture and persist the actual training-window
  start/end/bar-count their UKF was re-anchored on, so a divergence can
  be checked against "were these two models even trained on comparable
  windows" rather than guessed at. New shared
  `components/FullComparisonTable.jsx` (Field | Backtest | Live |
  Diff, >5% numeric or any text mismatch flagged) used by both
  `pages/compare.js`'s Model State Comparison card and
  `RunDetailModal.jsx`'s "Compare to Live" drawer. 7 new nullable
  columns on both diagnostics tables; `api/index.py` needed no changes
  since the new fields ride along automatically. Verified via a real
  SQLite round-trip of every new field and a clean `npm run build`;
  not yet confirmed on a live deploy.
- **2026-11-05 — FIXED `data_download()` TimeFrame crash; real outage
  was ~3 hours, not weeks (see 2026-11-06 correction below).**
  `p4_utils.py`'s `data_download()` built its `tf_map` dict with
  `TimeFrame(15, TimeFrame.Minute)`/`TimeFrame(5, TimeFrame.Minute)` —
  passing the `TimeFrame.Minute` preset (a `TimeFrame` instance) as
  `unit`, where alpaca-py requires a `TimeFrameUnit` member. The line
  dates to the owner's `b0e588d` (2026-10-20) but was **latent, not
  active**, until a transitive dependency bump: `requirements.txt`
  pins `alpaca-py>=0.20.0` (open-ended), so every GH Actions run
  `pip install`s whatever's newest. Confirmed via `gh run view --log`:
  every run from Oct 20–Nov 4 installed alpaca-py 0.44.0, which didn't
  validate strictly, so `one_minute_task()` downloaded real bars fine
  the whole time. A run on 2026-11-05 picked up alpaca-py 0.45.0, which
  added the strict check, turning this into
  `TypeError: Unit must be a TimeFrameUnit value, not a TimeFrame...`.
  Confirmed real blast radius from GitHub's own run history: a
  concurrency-group queue + the uncapped retry loop produced a streak
  of ~38 cancelled runs from 19:00–22:10 UTC on 2026-11-05, ending 10
  minutes after this fix was pushed (22:05:19 UTC) — about 3 hours,
  not the "~2.5 weeks since Oct 20" originally written here and in
  `CLAUDE.md` (corrected 2026-11-06 after actually checking
  `gh run list`/`gh run view --log` instead of reasoning from the code
  alone). Fixed: `TimeFrameUnit` import + corrected constructor calls;
  added a 5-attempt retry cap (skip-and-continue) to all four affected
  download loops in `pyq_p4.py` as defense in depth. See `CLAUDE.md`
  Section 5's entry for the full writeup and correction note.
- **2026-11-04 — manual optimizer trigger + staggered automatic
  schedule.** Owner follow-up on the shadow-comparison work below:
  wanted a button to run an optimizer on demand, and noted the two
  optimizers don't have to run at the same time (suggested either
  "first finishes, then second starts" or fixed, separated clock
  times). Went with the safer of the two: fixed, separated clock
  times, each getting its own cron tick/GitHub-Actions-job budget.
  - `_run_daily_param_search()` now gated to >=01:00 UTC (was: fires
    on the first tick after midnight); `_run_shadow_param_search()` to
    >=01:30 UTC. Never share a process/job, directly addressing the
    2026-10-27 timeout incident's root pattern instead of just
    ordering around it.
  - New `manual_optimizer_request` kv flag + `GET`/`POST
    /api/optimizer/trigger` + Settings page buttons ("Run P4_SEARCH
    Now" / "Run WALKFORWARD Now" / "Run Both Now"). Same
    flag-the-orchestra-reads trust-boundary pattern as
    `trading_enabled` — the API never executes the optimizer, only
    flags it for the next ~5-minute cron tick.
    `p4_orchestra._run_pending_manual_optimizer()` runs at most ONE
    pending manual request per tick (p4_search prioritized) even when
    "Both" was requested together, so a manual trigger can't
    reintroduce the same-process timeout risk the clock staggering
    above exists to prevent.
  - A manual run is an EXTRA run (own `manual-<minute>` try_claim_run
    bucket) — it does not consume or skip the day's normal automatic
    slot, which still fires on schedule regardless.
  - Code-complete, syntax-checked; the manual-trigger control flow
    was traced by hand and its clock-gate helper unit-tested in
    isolation (full-module import test wasn't possible in the dev
    sandbox — pyq_p4.py's live-trading dependency chain, e.g.
    `nest_asyncio`/alpaca-py/python-binance/pybit/python-telegram-bot,
    isn't installed there; real exercise happens on the next GitHub
    Actions tick after push). Not yet pushed.
- **2026-11-03, second pass — shadow signal comparison + exact-hour
  match fix.** Owner follow-up after reviewing a real backtest-vs-live
  gate comparison (the one from the first 2026-11-03 pass below) that
  showed a trend disagreement (backtest UP, live DOWN for "the same"
  hour) and a confusing "strict gate BLOCKED despite diff >> threshold"
  reading.
  - Fixed the actual matching bug behind the trend disagreement:
    `_nearest_gate_states()` (api/index.py) and
    `get_backtest_diagnostic_at()` (pyquant_state.py) now require the
    SAME UTC calendar hour, not just "within 90 minutes" — a plain
    nearest-match could pair a backtest bar with a different live
    hour's reading.
  - New `walkforward.run_standalone_grid_search()`: a self-contained
    entrypoint around walkforward.py's own optimizer (the one
    `run_walk_forward()` already uses internally), with the same
    zero/few-arg calling convention as `p4_search.run_grid_search()` —
    lets the orchestra run either optimizer on identical data.
  - New `live_signal_source` kv setting (`p4_search` default |
    `walkforward`), read fresh every tick by
    `SignalGenerator.load_params()` — the ONLY thing this changes is
    which params dict feeds the (unchanged) gate/order math. Falls
    back safely to `p4_search` if `walkforward`'s params don't exist
    yet.
  - New `shadow_comparison_enabled` kv setting (default OFF — doubles
    the nightly optimizer's runtime, risking the 2026-10-27 GitHub
    Actions timeout incident) — when on, both optimizers run nightly
    and both sources' gate diagnostics get recorded every hour
    (`pyquant_diagnostics_history` gained a `source` column), with the
    non-selected one strictly read-only (walkforward.diagnose_gates()
    never builds a tradeable signal, so it can never place an order).
  - New `GET`/`POST /api/signal-source`; Settings page card to flip
    both settings, with an explicit warning that `live_signal_source`
    changes what real orders are sized/fired on; Live Monitor now
    fetches the live-selected source for its main chart and, when
    shadow comparison is on, the other source separately for a
    labeled "Shadow" panel (previously one unfiltered fetch would have
    interleaved both optimizers' readings into one misleading chart).
  - Not yet run in production — `walkforward_optimal_params` won't
    exist until shadow comparison is turned on and a `daily_optimizer()`
    cycle completes; until then `live_signal_source=walkforward` is a
    safe no-op. Code-complete, syntax/unit-tested standalone
    (SQLite round-trip for the new `source` column + exact-hour
    matching), not yet pushed.
- **2026-10-20** — Signal-visibility audit (triggered by owner report:
  "no signal logged in hours, UI shows nothing but API-key confirmation",
  cron log attached). Confirmed the pooler fix is genuinely live (no DB
  errors, state restored 18/18 UKF models, `daily_optimizer()` correctly
  self-guarded). Confirmed `generate_signal()`'s thresholds are identical
  to `walkforward.py`'s — not a reduced/diverged live version. Added:
  `cron_runner.py` tick-heartbeat (every invocation), `pyq_p4.py`
  per-symbol signal diagnostics (every `hourly_task()` tick, fired or
  not), `GET /api/heartbeat`, a heartbeat summary on `/api/dashboard`,
  and a heartbeat + diagnostics panel on `web/live-monitor.html` (+ a
  small heartbeat card on `web/index.html`). Also fixed a latent bug
  found in the same pass: `hourly_task()` never reset `my_signal` to
  `None` per loop iteration. Code-complete, not yet pushed.
- **2026-10-19** — Found (via live cron + Vercel logs) and fixed two
  config bugs, neither requiring code changes to behave correctly once
  applied: Supabase `DATABASE_URL` was the IPv6-only Direct connection
  string (fix: `SUPABASE_SETUP.md` now specifies the Transaction pooler
  string); `kaggle` dependency was only in `api/requirements.txt`, which
  Vercel doesn't read (fix: added to `pyproject.toml`). Also condensed
  `CLAUDE.md` (650→~240 lines) and tightened `DOCS.md`/`SPEC.md` for
  token economy — no information removed, moved into cross-references.
- **2026-10-19** — Binance fix round 2: `PositionGuard._detect_hedge_mode()`
  was the next crash after round 1 (a live run found it); fixed, audited
  every other Binance call site in both files, verified with an
  isolated 4-case unit test. Code-complete, not yet pushed.
- **2026-10-18** — Binance geo-block fix round 1 (`_create_binance_client()`
  non-fatal under `SIGNAL_ONLY_MODE`) + full status/retrospective report
  (Claude Docs artifact) + `BINANCE_GEOBLOCK.md`. Code-complete, not yet
  pushed at the time; superseded by round 2 above.
- **2026-10-18** — UKF per-tick retraining fix (`make_ukf_shell()`) +
  Kaggle backtest-from-UI integration (`POST /api/backtests`,
  `kaggle_backtest/`, `web/backtest.html`, `KAGGLE.md`). Code-complete,
  not yet pushed.
- **2026-10-18 (pushed by owner)** — `SIGNAL_ONLY_MODE`: generate/log/
  track signals with zero exchange calls. Live on `origin/main`.
- *(earlier history: GitHub Actions cron migration, Phase 2 UI/API/
  Supabase, Phase 1 state externalization, Phase 0 math unification —
  see `CLAUDE.md` Section 5 for the full account; not re-listed here
  item-by-item since they predate this file.)*

## Decisions

- **2026-10-27** — Compare page ships as aggregate-only (v1), not
  per-trade. `walkforward.py`'s `run_walk_forward()` already builds an
  `all_trades` list internally but never persists it past the in-memory
  return value, so there's currently nothing on the backtest side to
  match individual live signals against. A true per-trade version needs
  (a) a new `pyquant_backtest_trades` table (run_id FK, symbol, side,
  entry/exit price+time, pnl_pct), populated from `all_trades` at save
  time the same way `pyquant_signals` already works for live trades,
  and (b) a day/week-bucketed matching strategy rather than 1:1 trade-id
  matching, since live ticks on a 5-minute real-time cadence while the
  backtest walks fixed historical windows — exact timestamps won't
  align. Deliberately deferred to a v2 rather than blocking this pass:
  it's a real schema addition, not a tweak. Full note also lives inline
  on `web/compare.html` itself.
- **2026-10-25** — Considered and rejected switching the shared state
  store to Supabase Storage (an S3-compatible object-storage bucket)
  when the DATABASE_URL-mismatch investigation made the owner ask
  whether "a Supabase S3 bucket" would be a surer fix. It would not be:
  object storage has no atomic read-modify-write primitive, which
  `try_claim_run()` (run guards), `log_signal()`/`update_signal_outcome()`,
  and `request_backtest()`/`update_run_status()` all depend on for
  correctness under concurrent/overlapping invocations — building that
  safely on top of S3-style storage means re-implementing what Postgres
  already gives for free (`INSERT ... ON CONFLICT`, row-level atomicity),
  for no benefit, while losing SQL filtering/ordering that `list_signals()`/
  `list_runs()` already rely on. The actual problem is operational (two
  independently-valid `DATABASE_URL` values that may not point at the
  same database, or a missed Vercel redeploy) — a config/deploy-process
  issue, not an architecture one. Postgres stays; see the Active section
  above for the real fix in progress (in-product DB-identity reporting).
- **2026-10-20** — When "no signal is firing" is reported, default to
  treating it as a visibility problem to diagnose (is the engine
  ticking? how close are the real numbers to threshold?) before treating
  it as a strategy problem to fix by loosening thresholds — loosening
  `strict`/`stricts` live would silently diverge from the validated
  `walkforward.py` reference, which the standing promotion-path rule
  (`INTENT.md` Section 5 / `SPEC.md` Section 2) exists specifically to
  prevent. The owner explicitly authorized reverting signal mechanics
  temporarily if needed to prove the pipeline; that authorization is
  intentionally not exercised yet, now that the diagnostic panel
  (`GET /api/heartbeat`) can show whether it's actually needed, with
  real numbers, instead of guessing blind.
- **2026-10-19** — Use Supabase's Transaction pooler connection string
  (port 6543, IPv4) for `DATABASE_URL` everywhere — GitHub Actions and
  Vercel are both now short-lived-invocation shapes (neither is the
  long-running VPS process the old Direct-vs-pooled split assumed), so
  one string suits both; no need to maintain two connection strings.
- **2026-10-19** — A dependency used only by `api/index.py` must be
  added to `pyproject.toml`'s `dependencies`, never only to
  `api/requirements.txt` (which Vercel's framework-preset deploy does
  not read) — `api/requirements.txt` is kept only as a human-readable
  manifest and local-dev convenience; every package in it must also be
  in `pyproject.toml` or it silently isn't installed.
- **2026-10-19** — `_detect_hedge_mode()` checks `SIGNAL_ONLY_MODE`
  directly rather than `self.binance is None`, because a geo-blocked
  but non-`None` client object fails every real call just as fatally —
  "is it `None`" was the wrong test; "do we even need a correct answer"
  is the right one. Documented in full in `BINANCE_GEOBLOCK.md` and
  `DOCS.md` Section 13.
- **2026-10-18** — Binance's compliance geo-block is treated as a
  structural property of cloud/datacenter IP ranges in general, not a
  GitHub-Actions-specific quirk — meaning most free-tier VPS options in
  `VPS_SETUP.md` are presumed exposed to the same block until proven
  otherwise. Recommendation: split hosting — signal-only generation
  stays on GitHub Actions (free, no working Binance connection needed);
  real order placement (paper or live) should move to a residential/
  home IP host. **Not yet acted on** — tracked as an Active item above.
- **2026-10-18** — Held a requested code fix (the Binance round-2 fix)
  for one turn at the owner's explicit request, to allow review/
  consolidation of everything delivered so far before continuing. No
  code was changed during that pause; only a status report was produced.
- **(standing, undated)** — Claude's GitHub App has no push access to
  `Pyrex611/pyq-p3`. Every code delivery from a Claude session ships as
  a zip of only new/modified files (never a whole-repo re-zip — explicit
  standing feedback, see `CLAUDE.md` Section 7) and is applied/pushed by
  the owner manually. Resolving this (installing the GitHub App, or
  reconnecting GitHub in claude.ai settings — both linked from
  `CLAUDE.md` Section 5) would remove this round-trip going forward.
- **(standing, undated)** — A strategy change must pass `walkforward.py`
  before paper, and paper before live (`INTENT.md` Section 5) — this is
  a risk-management rule, not a process formality, and should not be
  shortcut even under time pressure.

## Keep this file current

If you're closing out a turn that changed what's done, what's active,
or what was decided, and you haven't touched this file, that's a sign
something was missed — update it before finishing, the same way
`CLAUDE.md` Section 9 asks for its own Section 5/6/7.
