# orderflow-bot

An order-flow and options-positioning toolkit for CME micro futures (MNQ, MES, MGC, M6E):
a tick-level footprint engine, NQ / euro-FX options analytics (GEX, implied vol, flow),
risk sizing, prop-firm guardrails, broker execution (FTMO via MT5, Interactive Brokers),
a TradingView webhook bridge, and the pre-registered research that tested trading rules
on 2023–2026 data.

> **Status (Sep 2026):** the infrastructure is built and tested. **No mechanical entry rule
> passed an out-of-sample test** (see [Research results](#research-results)). The bot is
> currently used to **forward paper-test** the one candidate that stayed positive in two
> confirmation years (L2), via TradingView alerts. Nothing here is financial advice; test on
> paper / the FTMO Free Trial / IBKR paper before risking money.

---

## What's in it

| Area | Files | What it does |
|---|---|---|
| Market data engine | `orderflow/core.py`, `hub.py`, `aggregator.py`, `adapters.py` | Databento MBO → order book → footprint bars (bid/ask volume per price, delta, CVD). Downloads are cached as `.dbn` and written atomically with retry. |
| Signals & indicators | `orderflow/signals.py`, `indicators.py`, `filters.py` | Imbalances, stacked imbalances, divergence, session / 08:30-anchored VWAP, short-gamma fade veto. |
| Options analytics | `orderflow/options.py`, `gex.py`, `netdrift.py` | NQ/MNQ (all weekly/EOM families) and euro-FX options: flow with spread-leg decomposition, open interest, Black-76 GEX from settlement parity, implied vol, expected move, Net Drift. |
| Risk | `orderflow/risk.py`, `config.py` | ATR stops/targets/size from $ risk (default **$300**), GEX stop multiplier (MNQ only), open-ATR scaling, per-instrument tick / $ per point. |
| Trading | `orderflow/trade.py`, `guard.py`, `execution.py`, `live_exec.py` | Paper brackets; FTMO-style account guard (5% daily / 10% total loss with buffer, loss streak, news blackout, weekend flat); MT5 (FTMO) and IBKR bracket executors; dry-run executor; single broker thread. |
| TradingView bridge | `orderflow/webhook.py`, `run_webhook.py`, `start_bot.*`, `tradingview/*.pine` | Receives TradingView alert webhooks (secret, dedupe, session filter, journal) → guard → broker. |
| Forward-test scoring | `score_journal.py` | Replays every journaled alert on real 1-min bars and reports win rate, avg R, net $, drawdown. |
| Research | `research_*.py`, `calibrate_*.py`, `diag_*.py`, `run_calibration.py`, `run_bracket_eval.py` | Pre-registered tests and calibrations (all results below). |

---

## Setup

Python 3.10+ on Windows (tested on 3.14).

```bat
git clone https://github.com/Masterly-dev-creator/orderflow-bot.git
cd orderflow-bot
py -m pip install -r requirements.txt
```

Environment variables (set them in your shell or Windows settings — never commit them):

| Variable | Needed for |
|---|---|
| `DATABENTO_API_KEY` | anything that downloads market data (research, scoring, live feeds) |
| `TV_WEBHOOK_SECRET` | the TradingView webhook (the launcher creates one if missing) |
| `FTMO_LOGIN`, `FTMO_PASSWORD`, `FTMO_SERVER` | `--execute ftmo` (optional: without them it uses the logged-in MT5 terminal) |

Data files (`*.dbn`, `*.csv`), `calibration/`, `logs/` and video transcripts are git-ignored.
Databento data is licensed — don't commit or redistribute it.

---

## Forward testing L2 with TradingView (current workflow)

1. One-time: `winget install --id Cloudflare.cloudflared`
2. Start the bot (dry run: logs orders, sends nothing): **double-click `start_bot_ny.bat`**
   (New York session filter built in), or from a command prompt:
   ```bat
   start_bot.bat -Sessions ny_rth
   ```
   It prints the **webhook secret** and the **TradingView webhook URL**, and restarts the
   receiver / tunnel if either stops.
3. In TradingView (a plan with webhook alerts):
   - add `tradingview/l2_band_reversal.pine` to a **1-minute MNQ chart**, paste the secret
     into its "Webhook secret" input;
   - create an alert: condition = the script, **"Any alert() function call"**,
     Webhook URL = the printed URL.
4. Weekly: `py score_journal.py` → trades, win %, avg R, net $, max drawdown
   (alerts too recent for Databento's historical feed show as "pending").
5. **FTMO trial ($25k):** install MetaTrader 5 from the FTMO client area, log in to the trial
   in it yourself, switch on Algo Trading (and Tools → Options → Expert Advisors → Allow
   algorithmic trading), check it with
   `py mt5_check.py --path "C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe" --symbols MNQ=US100.cash --risk-usd 175`
   (read-only: account, algo-trading permission, symbol names, sizing), then double-click
   **`start_bot_ftmo.bat`** ($175 risk, 5% / 10% guard, `ny_rth`). No password is given to the
   bot; it trades whatever account that terminal is logged into, and `-Mt5Path` picks the
   terminal when several MT5s are installed.
   Other MT5 firms work the same way (`-Execute mt5 -Mt5Symbols "MNQ=<name>"`) **if they allow
   Expert Advisors** — FundedNext does not.

Notes: the free quick-tunnel URL changes when the tunnel restarts — update the alert
(a named Cloudflare tunnel gives a permanent URL). The Pine script mirrors the tested Python
rule but has not been verified inside TradingView yet — compare its chart labels with the
journal during the first weeks.

### Webhook alert format

```json
{"secret": "...", "symbol": "MNQ", "action": "buy", "price": 25000,
 "stop": 24960, "target_r": 2, "id": "unique-id", "strategy": "name"}
```

`action`: buy / sell / flat. Stop as `stop` (price) or `stop_points`; target as `target`,
`target_points` or `target_r` (default 2R). Duplicate `id`s are ignored; every alert —
accepted or rejected, with the reason — goes to `calibration/webhook_journal.csv`.
Sessions (`--sessions` / `-Sessions`): `asia`, `london`, `newyork` (his LuxAlgo UTC windows),
`ny_rth` (08:30–15:00 CT), or `HH:MM-HH:MM@Area/City`. Flat alerts always pass.

---

## Other entry points

```bat
:: live footprint bars (+ GEX context, paper brackets; optional real execution)
py run_live.py --symbol MNQ --gex
py run_live.py --symbol MNQ --gex --execute ibkr --account-size 25000 --ibkr-port 7497

:: replay a historical window (MBO, cached) with GEX, risk plans and paper brackets
py run_backfill.py --symbol MNQ --contract MNQZ5 --start 2025-11-21T14:30 --end 2025-11-21T16:30 --options-day 2025-11-20

:: daily options report (flow, OI, GEX / implied vol)
py run_options_backfill.py --day 2025-11-21
py run_options_backfill.py --day 2025-11-20 --product eur

:: all tests (each prints ALL ... PASSED)
for %t in (core signals options gex netdrift filters risk trade execution adapters webhook score_journal) do py -m tests.test_%t
```

Every data-downloading script has a free `--cost` estimate and caches what it downloads,
so re-runs are free.

---

## Research results

All tests were **pre-registered** (rules and pass bar fixed before looking at the data) and
judged on sessions not used to design them. Pass bar: ≥ 30 trades, average R > 0, the
session-bootstrap 95% confidence interval's lower bound > 0, and (later tests) positive in
both halves. About $130 of Databento data across 2023–2026.

| Idea | Test data | Result |
|---|---|---|
| Stack-imbalance triggers + paper brackets | 19 sessions 2025 | −0.04R, no edge |
| VWAP / momentum filters | dev/holdout 2025 | worked on dev, gone on holdout |
| Regime switch (ORB in short gamma, VWAP fade in long gamma) | 56 fresh sessions 2025 | −0.035R, fail |
| GEX-level breaks; Net Drift (NQ options flow) | 56 sessions 2025 | −0.03R; no predictive power |
| Short-gamma GEX breaks + veto | 58 sessions Mar–May 2025 | +0.05R, inconclusive |
| Footprint absorption at key levels | Jan–Apr 2026 | too rare to test |
| NeverStoppedOut framework (VWAP-band reversal, 3-mode ORB, ES/NQ SMT) | 106 sessions Apr–Sep 2026 | fail (S2 +0.33R near miss) |
| → confirmation of the same rules | 229 sessions 2024 | S1 −0.17R, S2 −0.09R, S3 −0.11R: fail |
| → final: inverse ORB + band hit (L1), his band rule (L2) | 228 sessions 2023 | L1 +0.05R, **L2 +0.37R** (34 trades; also +0.12R in 2024) — both fail the bar |

**What did hold up (descriptive / risk, not entries):**
- NQ options data mechanics: weekly/EOM families carry ~94% of volume; spread legs must be
  decomposed (98.6% of cleared volume reconciled); trade `side` = aggressor.
- **Fading in short gamma loses** (−0.65R, CI fully negative, fresh data) → the veto in `filters.py`.
- GEX adds a small, significant stop-width effect **on MNQ only** (×1.09 at −$1bn); euro GEX has none.
- Opening-range ATR scaling per instrument (MNQ 2.90, MES 2.51, MGC 1.70, M6E 1.23).
- Matching his exact TradingView settings (Globex-anchored VWAP, 1.28/2.01/2.51/3.09 SD bands)
  made the rules worse on 2024, not better.

Details, per-session numbers and scripts: `research_*.py` docstrings and the commit history.

---

## Maintenance

- **Contract rolls** — `orderflow/config.py` holds the live front months (currently `Z6`).
  Roll MGC to `MGCG7` in late November 2026 and MNQ / MES / M6E to `H7` around 2026-12-10.
  IBKR rejects expired contracts (the executor says to update the config); FTMO CFDs don't expire.
- Historical replays of old data pass `--contract` (e.g. `MNQZ5`) so they hit the cache.
- Live paths (`run_live.py`, MT5 / IBKR executors, the Pine script) are tested with fakes
  and dry runs; run them on paper accounts before trusting them.
