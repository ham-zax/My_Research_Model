# Dynamic Session Handoff — Wealth-Creation Research Lab

*Last updated: 2026-11-21 (Ready for Fresh Chat — zero context bloat)*

> **To start the fresh chat cleanly, paste this single line:**
> *"Read `AGENTS.md`, `SESSION_HANDOFF.md`, and `RESEARCH_LOG.md` in `/home/hamza/repo/My_Research_Model` on WSL, remember our plain-English communication style, and let's build Milestone #1 from our Session 2 Action Plan."*

---

## 1. How to Communicate With Hamza (READ FIRST — NON-NEGOTIABLE)
- **Plain English, sharp colleague / blog style:** Explain every strategy, research paper, edge, and test result so it is 100% intuitive **without needing to know a single line of code**.
- **Zero raw code jargon or internal codenames** unless he explicitly asks: never drop `S2`, `S4`, `P1b`, `s2b_haa`, function names, or line dumps into prose. Speak in real trading language: *T-bills, crash-shield, pension month-end rush, VIX airbag, Asia vs. US hours, worst crash, yearly growth, fees*.
- **Think originally — DO NOT PARROT:** Hamza explicitly pushed back when we merely echoed his brainstorm back with citations. Bring **genuinely novel, unconventional structural edges** (forced market plumbing, institutional calendars, read-only derivatives weather radars, cross-market spillovers, asymmetric risk engineering) that everyday traders miss.
- **Honest candor + grounded empathy:** Hamza is an exceptional problem solver navigating unemployment and a rough crashing market, aiming for **genuine long-term wealth creation with minimum risk**. Never hype fragile backtests, never hide rule-outs or fee erosion, and never encourage risking survival money on untested live code.
- **Tactical discipline:** Don't build seven messy things at once. Rule out weak ideas fast, keep only fee-proof survivors, and isolate one clear upgrade per commit.

---

## 2. How to Access the System, Repos, Papers & Live Free Data
- **Host:** `wsl_webharness` (`personal`, cwd `/home/hamza`, ~7 GB shared RAM — run **one heavy job at a time**).
- **Main Repository:** `/home/hamza/repo/My_Research_Model` (branch `main`).
- **Companion Reference Repo (Read-Only):** `/home/hamza/repo/qap` (**Quantitative Anchored Pairs** — Hamza's own long-only spot crypto inventory-rebalancing & pair-rotation system; great inspiration for upgrading Copula pair rotation + cash valve).
- **Tool Routing:** Use `local_fallback_dispatch` (`server="dev"`) for writes, edits, git, and shell runs; use `dev_read` / `dev_list_directory` / `dev_search` for read-only inspection.
- **Python Environment (Always `uv`, never bare `pip`):**
  - Full test suite: `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval --extra test pytest -q`
  - Real ETF & Crypto baseline lab: `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval python scripts/run_real_spot_lab.py --arena both`
  - Structural Plumbing Alpha lab: `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval python scripts/run_structural_alpha_lab.py`
  - Behavioral World Simulator v2 lab: `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval python scripts/run_world_v2_lab.py --episodes 100`
  - 2019–2026 Reality Fidelity & Torture-Test Audit: `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval python scripts/run_reality_fidelity_audit.py --alt-histories 80 --stress-paths 40`
- **How to Research Papers & Websites:**
  - Use `google:search` (and/or local `open-websearch`) to find and verify 2024–2026 papers on arXiv, NBER, SSRN, BIS, HBS, MDPI. **Always verify actual equations and out-of-sample caveats** before trusting an abstract, and log honest Deep-Dive Status (`DEEP-DIVED` vs `ABSTRACT / PARTIAL`) in `RESEARCH_LOG.md`.
- **Working FREE Real-Market Data Feeds (Zero API Keys, Cached in `data/real_spot/`):**
  - **Yahoo Finance Chart API** (`src/mfsm_sim/real_data.py` & `structural_data.py`): US ETFs, US stocks, Indian NSE stocks (`.NS`), `TLT`, `BIL`, `^VIX`, `^VIX3M` (12 years daily total-return adjusted). *(Do NOT use `stooq.com` — blocked by HTML bot wall on WSL.)*
  - **Binance Public Spot API** (`api.binance.com/api/v3/klines`): Daily & 4-hour spot OHLCV + exact spot `taker_buy_volume` (multi-year history).
  - **Binance Public Futures Funding API** (`fapi.binance.com/fapi/v1/fundingRate`): Multi-year 8-hour perpetual funding history used strictly as a **read-only crowding weather radar**.
  - **Polymarket Public API** (not wired yet): Free public prediction-market odds history for future Truth-Market Divergence testing.
- **Mandatory Repo Discipline (`AGENTS.md` + `RESEARCH_LOG.md`):**
  - Actively evolving lab — **no legacy lock-in**. Upgrade/replace old simulator code freely.
  - Spot-only execution default (long-only cash, no derivatives traded, no shorting), unless Hamza explicitly opens a new research lane; read-only derivatives/liquidity data is explicitly encouraged.
  - Append every experiment + paper deep-dive to `RESEARCH_LOG.md` and commit cleanly/atomically once tests pass. Never commit `data/`.

---

## 3. Complete Map of Findings So Far (Sessions 1 — Entries #000 to #003)

### Clean Git Save Points (Any Milestone Revertible in 1 Command)
- `4ba3495` — Legacy baseline snapshot (pre-pivot).
- `528df7e` — Extensible spot-only synthetic lab + `AGENTS.md` + `RESEARCH_LOG.md` Entry #001 (5 synthetic 2024–2026 paper modules).
- `6350eee` — Real-Market Spot Lab (`real_data.py`, `real_backtest.py`, `real_strategies.py`) + Entry #002.
- `84b9468` — Initial `SESSION_HANDOFF.md`.
- `9c5228d` — Structural Plumbing Alpha Lab (`structural_data.py`, `structural_alpha.py`, `run_structural_alpha_lab.py`) + Entry #003.
- `1bbca57` — **Behavioral & Structural World Simulator v2** (`world_v2.py`, `run_world_v2_lab.py`, `test_world_v2.py`) + Entry #004.
- *(Current commit)* — **2019–2026 Alternate-History Reality Engine** (`reality_engine.py`, `run_reality_fidelity_audit.py`, `test_reality_engine.py`) + Entry #005. **All 488 tests passing.**

### 2019–2026 Reality Fidelity Engine Status — BUILT & VERIFIED (Entry #005)
- **22 / 22 fidelity metrics IN-BAND** across 80 alternate timelines for both US ETFs (2019–2026) and Spot Crypto (2020–2026): matches real fat tails (US kurtosis `+13.8`), real overnight gaps (`−10.4%`), real volatility storms, and real cross-asset crash contagion (`0.52 → 0.66`).
- **Harsh Friction Proof (Next-Open Overnight Gap + Volatility-Linked Panic Slippage up to 40.5 bps):**
  - **Canary Crash-Shield + Options Airbag SURVIVED:** Real 2020–2026 barely budged from `+13.8% / −18.6% DD` (ideal close) to **`+13.2% / −19.7% DD / Sharpe 0.91`** under harsh gap + panic slippage.
  - **Month-End Pension Calendar TRAP EXPOSED:** Collapses to `−0.5%/yr` if executed at next morning's open instead of Market-on-Close (MOC) right before the bell.
  - **Spot Crypto Vol-Capped Trend SURVIVED 40 alternate 3-year timelines:** Beat BTC Sharpe (`1.08 vs 1.00`), higher win-path rate (`85% vs 80%`), and slashed median crash from `−53.3%` down to **`−31.5%`** (worst-10% crash `−52.4%` vs `−78.1%`).

### Behavioral World Simulator v2 Status — BUILT & VERIFIED (Entry #004)
All 5 upgraded forces are now live, tested, and strictly spot-only:
1. **Hype Waves & FOMO Spirals:** Selling vertical euphoria into cash made **+10.51%** (81% win, −7.0% avgDD) vs. Buy & Hold **+3.83%** (−25.6% avgDD).
2. **Reflexive Crowd Traps** (Bear Traps + Genuine Breakdowns + Bull Traps): Liquidity-sweep harvester made **+1.72%** (80% win, −1.6% avgDD) vs. Buy & Hold **−5.32%**.
3. **Two Kinds of Scandals** (50% PR Panic / 50% Real Fraud, identical on Day 1): Waiting 4–9 ticks for floor hold + hard stop made **+2.91%** (worst 5% **0.00%**) vs. Day-1 Blind Dip-Buy **−9.20%** (worst 5% −29.3%).
4. **Mechanical Plumbing** (Gamma-Flip radar + Leveraged-ETF flow + Pension calendar): Built & verified non-flattering on quiet volatility.
5. **Coupled Asset Twins** (asymmetric lower-tail crash coupling + 15% permanent breakup risk): Empirical-copula spot pair-rotator + macro cash valve made **+0.10%** vs. passive 50/50 **−22.70%** (+22.8 percentage points outperformance, cutting drawdown in half).

### Part A — Previous 5 Core Findings (Real 2016–Nov 2026 Markets)
1. **Canary Crash-Shield Momentum (Survivor #1 — Upgraded to Monster Status):**
   Using true T-Bills (`BIL`) + 5-day staggered execution + Read-Only `VIX/VIX3M` Crash-Spike Airbag:
   - **11-year record (2016–Nov 2026, 10 bps fees):** **+14.9%/yr** (beats S&P 500 +14.1%), **worst crash cut nearly in half from −33.7% to −17.8%**, Sharpe **1.10**, Calmar **0.84**, and **ZERO negative calendar years in 11 straight years** (`2018: +11.1%`, `2020: +27.9%`, `2022: +0.2%`, `2025: +18.9%`, `2026: +23.2%`).
   - **Fee Torture Test Passed:** Even at 2.5x fees (`25 bps`), pure `HAA + BIL` still makes **+14.2%/yr** full and **+13.1%/yr** OOS (`2022: −0.8%`, `2026: +22.2%`).
2. **Vol-Capped Spot Crypto Trend + Cash Shield (Survivor #2 — Survived 2025–2026 Crash, Needs Lower Turnover):**
   - Unseen OOS (`2024–Nov 2026`): **+12.0% to +13.7%/yr**, MaxDD **−25% to −26.5%** (vs BTC −53% and Top-8 −69%), **+16.2% in 2025**, only **−7.3% to −10.6% in 2026 crash** while sitting 65% in cash.
   - **Exposed Flaw to Fix:** High turnover (`20x/yr`) gets hurt badly under 35 bps stress fees (`+12.0% → +7.6%` OOS; `+5.4% → +1.3%` full) and took a −35% hit in 2022. Needs slower rebalance + hysteresis band + BTC macro canary.
3. **Standalone Daily Panic Dip-Buying — RULED OUT:**
   - Looked awesome in the virtual simulator, **failed in real markets**: US ETFs `+0.8%/yr` (`−36%` crash); Spot Crypto `−10.1%/yr` (`−37%` in 2026). Our Conformal Cash Bouncer saved capital only by sitting 95–99% in cash.
4. **Weekly ETF Switching & Standalone Volatility-Managed Equities — RULED OUT:**
   - Weekly GTAA churn halved ETF returns (`+5.2%` OOS). Oct 2026 pre-registered replication proved pure vol-managed equity factors collapsed post-2016 after fees.
5. **Standalone VIX Radar & Overnight-Only HAA Ranking — RULED OUT:**
   - Standalone VIX radar on SPY/QQQ bled `−22.6% / −34.7%` in 2022's slow grind (VIX is a *crash-spike airbag*, not a bear-market trend filter). Overnight-only ranking inside HAA dropped return from `+15.9%` to `+12.1%`.

### Part B — The 6 Unconventional Structural-Plumbing Frontiers (Status & Today's Breakthroughs)
1. **Forced Mechanical Giants — Month-End Pension Calendar (`Harvey et al. NBER w33554, 2025`) — TESTED & NEW SURVIVOR #3!**
   - **Real OOS (2022–Nov 2026, 10 bps fees):** **+7.0%/yr**, MaxDD **−3.9%**, **Sharpe 1.48**, **Calmar 1.81**, **+10.1% in the 2022 bear market crash**, sitting **90% in T-Bills**!
   - *Next fix:* Plug its 2020 COVID bleed (`−10.8%`) with a VIX panic veto, and test **Single-Stock Leveraged ETF Closing-Flow Spillovers** (Aug 2026 paper).
2. **Invisible Physics Switch (Read-Only Derivatives Weather Radar) — PARTIALLY TESTED (1 WIN, 1 REDO):**
   - **WIN:** Read-only `VIX/VIX3M` airbag inside HAA slashed worst 11-year drawdown from **−25.0% → −17.8%** with zero negative years.
   - **NEEDS REDO:** First simple Binance Funding-Rate euphoria trim barely moved crypto returns (`+12.3%` vs `+12.0%`). Need to test **extreme funding + open-interest + parabolic extension** as an actual *cycle top profit-taker* (like BTC 57k → 126k → 60k).
3. **Two-Tribes Clock Anatomy (Overnight vs. Daytime + Crypto 3-Continent Clock) — SHOCKING REAL DISCOVERY:**
   - **US ETFs (2016–26):** `IWM` Overnight **+366.8%** vs Daytime **−42.4%**; `GLD` Overnight **+302.3%** vs Daytime **−17.9%**; `TLT` exact mirror opposite (**−26.4%** Overnight vs **+23.2%** Daytime).
   - **Crypto 4h Sessions (2022–26):** `ETH` HODL `−56.9%` yet **US hours `+31.6%`** (`+46.4%` OOS) vs Europe `−55.6%`; `SOL` HODL `−61.5%` yet **Asia hours `+330.9%`** vs US `−76.8%`; `BNB` **Asia `+77%` + US `+54%`** (`+164%` OOS) vs Europe `−71%`; `BTC` **Europe `+39%` + US `+22%`** vs Asia `−25%`.
   - *Key constraint:* Daily in/out session churn gets eaten by taker fees — must harness via **coin-specific dominant-continent accumulation filters** or zero/low-fee execution.
4. **Phantom Supply Cliff (Token Unlock Panic vs. On-Chain Inflows + Corporate Buyback Blackouts) — QUEUED FOR SESSION 2.**
5. **Quiet Cousin Supply-Chain Lead-Lag Spillovers (`JFQA Nov 2025`) — QUEUED FOR SESSION 2** (e.g., Nvidia/BTC confirmed breakouts → lagging semiconductor suppliers / ecosystem coins).
6. **Truth-Market Divergence (Polymarket / Kalshi vs. Spot) — QUEUED FOR SESSION 2** (free Polymarket public API).

### Part C — Complementary Active Engines Still on the Workbench
- **Supercharged Copula Pair-Rotator + Macro Cash Valve** (upgrading Hamza's `repo/qap` with nonlinear tail copulas + cash escape hatch for crypto twins & stock/ETF twins).
- **Cycle / Euphoria Profit-Taker + Liquidity-Sweep Bear-Trap Engine** (selling parabolic hype like BTC 126k instead of waiting for a 100d SMA break; catching failed breakdowns / Halperin's *Marketron* crowd traps).
- **Indian Spot Equities Arena (NSE / NIFTY `.NS` via Yahoo)** with realistic Indian delivery costs (brokerage + STT) for cross-continent validation & local practicality.

---

## 4. Session 2 Tactical Action Plan (Do in Order — One Clean Milestone Per Commit)

1. **Milestone #1 — Build & Torture-Test the "All-Weather Core Portfolio" (Combining Survivors #1 + #3 + VIX Airbag):**
   - Combine **Canary Crash-Shield (`HAA + BIL + VIX Airbag`)** with **VIX-Guarded Month-End Pension Rebalancer** (which sits 90% in T-Bills and makes +10% in bear markets!) — check correlation, parameter-stability heatmap (prove zero magic-number overfitting), and test the exact same core logic on **Indian Spot ETFs/Stocks (`.NS`)**!
2. **Milestone #2 — Overhaul Crypto Spot into a Low-Turnover Cycle & Copula-Pair Harvester:**
   - Cut crypto turnover from `20x/yr` down to `< 6x/yr` (slower trend + hysteresis band + BTC macro canary) so it survives `35 bps` fees cleanly.
   - Add **Parabolic Euphoria Profit-Taking** (distance from trend + vol blow-off + funding extreme) + test **Copula Pair-Rotation with Cash Escape Hatch** (upgrading `repo/qap`) on `BTC/ETH/SOL/BNB`.
3. **Milestone #3 — Test Two Fresh Unexplored Structural Alphas (Quiet Cousin Lead-Lag + Single-Stock Leveraged ETF Closing Flows or Polymarket Divergence):**
   - Build strictly causal, fee-adjusted real-market tests; keep what survives, ruthlessly kill what fails.
4. **Milestone #4 — Live Zero-Code Paper-Tracking Signal Sheet:**
   - Once 2–3 real-market survivors pass torture tests (including Indian NSE `.NS`), add a simple daily/weekly plain-English **Paper-Trade Signal Dashboard** showing exact current spot allocations as of today (Nov 2026) so Hamza can track them live on paper with zero risk before ever committing capital.
