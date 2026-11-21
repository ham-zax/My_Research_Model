# Dynamic Session Handoff — Wealth-Creation Research Lab

*Last updated: 2026-11-21 (Dynamic — update before closing the current chat so the next fresh session starts with zero context bloat.)*

---

## 1. How to Communicate With Hamza (CRITICAL)
- **Plain English, sharp colleague / blog style:** Explain every strategy, research paper, math insight, and test result so it is crystal clear **without needing to know a single line of code**.
- **Zero raw code jargon or internal codenames** unless he explicitly asks: never drop `S2`, `S4`, `MFSM-RE-1`, `P1b`, function names, or file-line dumps into explanations. Talk in real-world trading terms: *cash, dips, euphoria exits, pair rotation, worst crash, yearly growth, crowd traps, fake volume*.
- **Honest candor + grounded empathy:** Hamza is an exceptional problem solver currently navigating a tough financial/employment period and a crashing market. The goal is genuine **wealth creation with maximum edge and minimum risk**—never hype fake backtests, never hide failures, and always keep real-market truth separate from simulator results.
- **Tactical discipline:** Don't build seven things blindly at once. Rule out weak ideas fast, keep only survivors, and isolate one clear upgrade per milestone.

---

## 2. How to Access the System & Run Everything
- **Host:** `wsl_webharness` (`personal`, default cwd `/home/hamza`, ~7 GB shared RAM — run **one heavy job at a time**).
- **Main Repository:** `/home/hamza/repo/My_Research_Model` (branch `main`).
- **Companion Reference Repo (Read-Only Reference):** `/home/hamza/repo/qap` (**Quantitative Anchored Pairs** — Hamza's own long-only spot crypto inventory-rebalancing & pair-rotation system built around two-coin coupling + shared anchor dynamics; use its core intuition as inspiration and push beyond it).
- **Tool Routing:** Route writes, edits, git commands, and shell execution through `local_fallback_dispatch` (`server="dev"`). Use `dev_read`, `dev_list_directory`, `dev_search` for read-only inspection.
- **Python Environment:** Always use `uv` (never bare `pip install`):
  - Full test suite: `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval --extra test pytest -q`
  - Real-market lab (US ETFs + Binance Spot Crypto): `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval python scripts/run_real_spot_lab.py --arena both`
  - Synthetic spot lab: `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval python scripts/run_spot_experiment.py --preset mfsm_default --ablation`
- **Mandatory Repo Rules (`AGENTS.md` + `RESEARCH_LOG.md`):**
  - This is an **actively evolving lab**—no legacy lock-in. Upgrade, refactor, or replace old simulator code freely whenever a stronger hypothesis demands it.
  - Log every meaningful experiment, pivot, and paper in `RESEARCH_LOG.md` with exact citations, why we chose it, and honest Deep-Dive Status (`DEEP-DIVED` vs `ABSTRACT / PARTIAL`).
  - Commit cleanly and atomically (`feat(...):`, `exp(...):`) after tests pass so every milestone can be reverted cleanly. Never commit `data/` dumps.

---

## 3. How to Access Websites, Research Papers & Real Market Data
- **Web & Academic Paper Search:** Use native `google:search` (and/or local `open-websearch` on WSL) to discover and verify 2024–2026 papers on arXiv (`q-fin.*`, `cs.LG`), SSRN, BIS, HBS, MDPI, Springer. **Always verify actual equations and out-of-sample caveats** before trusting an abstract—mark gaps explicitly in `RESEARCH_LOG.md`.
- **Free Real-Market Spot Data (Already Working, Zero API Keys):**
  - **US ETFs / Stocks / Indian NSE Stocks (`.NS`):** Yahoo Finance chart API (`https://query1.finance.yahoo.com/v8/finance/chart/{SYMBOL}?range=12y&interval=1d`) via `src/mfsm_sim/real_data.py` (cached under `data/real_spot/yahoo_etfs/`). Use `adjclose` so dividends/splits are included accurately.
  - **Binance Spot Crypto (Daily / Hourly / 4H + Exact Spot Taker-Buy Volume):** Public endpoint `https://api.binance.com/api/v3/klines?symbol={SYM}&interval=1d&limit=1000` via `src/mfsm_sim/real_data.py` (cached under `data/real_spot/binance_spot_daily/`). Gives exact buyer-initiated vs. seller-initiated spot volume!
  - *(Note: `stooq.com` returned an HTML bot challenge on WSL—use Yahoo Finance and Binance public endpoints instead.)*

---

## 4. Current Repository State & Clean Undo History
- `4ba3495` — Legacy baseline checkpoint (pre-pivot snapshot).
- `528df7e` — Spot-only extensible research lab + `AGENTS.md` + `RESEARCH_LOG.md` Entry #001 (5 synthetic paper modules tested across 3 virtual worlds).
- `6350eee` — Real-Market Spot Lab (`real_data.py`, `real_backtest.py`, `real_strategies.py`, `run_real_spot_lab.py`) + `RESEARCH_LOG.md` Entry #002. All **474 tests passing**.

### What Real Data (2016 – Nov 20, 2026) Already Proved vs. Ruled Out
- **Ruled Out:** Blind daily dip-buying on ETFs (+0.8%/yr, −36% crash) or crypto (−10.1%/yr, −37% in 2026); weekly ETF churning; standalone volatility-managed equities (refuted by Oct 2026 pre-registered replication).
- **Survivor #1 (US Multi-Asset Spot ETFs):** *Canary Crash-Shield Momentum* (`HAA` + 5-day staggered book) — **+15.3%/yr** full (2016–26) and **+13.9%/yr** unseen OOS (2022–26) with **−14.6% max crash** (vs S&P 500 +10.2% / −24.5%), **−2.6%** in 2022, **+23.1%** YTD in 2026.
- **Survivor #2 (Binance Spot Crypto):** *Vol-Capped Spot Trend + USDT Cash Shield* — **+13.7%/yr** unseen OOS (2024–26) with **−26.5% max crash** (vs BTC −53% and Top-8 −69%), **+16.2%** in 2025, only **−7.3%** in 2026 crash while sitting 65% in cash.

---

## 5. Expanded Frontier (Active Brainstorming Direction — Nov 21, 2026)
Hamza wants to go **far beyond passive buy-and-hold-until-cash**—no rigid rule locks, everything applied across **crypto, stocks, and multi-asset markets**, focused on **real wealth creation with minimum risk**:
1. **Active Cycle & Euphoria Profit-Taking** (buy deep fear, sell vertical euphoria, re-buy the next flush—like BTC 57k → 126k → 60k → 80k—using asymmetric breakout/continuation + parabolic exhaustion triggers).
2. **Next-Gen Copula / Anchored Pair Rotation (Upgrading `repo/qap`)** — Instead of holding one coin through a −40% drop or shorting a pair, use **nonlinear tail copulas** (Tadi & Witzany 2025; Vine Copula `arXiv:2610.20037`) to rotate spot inventory between coupled assets + a cash escape hatch when the shared anchor breaks, harvesting volatility ("rebalancing bonus / Shannon's Demon").
3. **Reflexivity & 4th-Dimension Crowd-Trap ("Anti-Pattern") Trading** — Based on **Igor Halperin's *Boom-Busty Marketron* (`arXiv:2611.01185`, Oct 31, 2026)**: patterns work because crowds react to them, then *break* when crowds over-crowd and try to front-run each other (liquidity sweeps / failed breakouts / stop-hunts).
4. **Event, Hype, IPO & Scandal Overreaction Engine** — Riding early hype/IPO pops with tight trailing exits, waiting for the post-hype washout dip, and separating temporary headline panics (scandal overreactions) from structural value destruction.
5. **Cross-Asset Lead-Lag Spillovers** — Slow information diffusion across fragmented coins/sectors (Guo et al. 2024; `arXiv:2606.00071`).
6. **Upgrading the World Simulator** — Inject **Hype Waves, Reflexive Crowding Loops, Copula-Coupled Pairs, and Sudden Scandal Shocks** so we can stress-test these systems on regimes that haven't even happened yet, then validate every survivor on real continuous market data.

---

## 6. Pending Next Moves (Update Before Switching Chats)
- Continue brainstorming with Hamza in this session to pick the **top 2–3 next-gen strategy prototypes** to build and test next.
- Before starting the fresh chat, update Section 5 & 6 of this file with our exact chosen priorities, then tell the new session: *"Read `AGENTS.md`, `SESSION_HANDOFF.md`, and `RESEARCH_LOG.md`, and let's build the next milestone."*
