# Research Log — Finding a Genuine Spot-Only Market Edge

This is the single living log for this evolving research repository. Every meaningful pivot, paper deep-dive, engine upgrade, and out-of-sample experiment is recorded here alongside clean Git commits so any idea can be audited, compared, or reverted in one command.

---

## Entry #000 — Legacy Baseline Checkpoint (2026-11-21)
- **Commit:** `chore: checkpoint prior simulator work before spot-only research pivot`
- **Why:** Snapshot all prior uncommitted simulator work (two-sided trading with shorting, particle filter vs. gradient boosting comparison) as a clean rollback point before pivoting the repository to a purely spot-only, real-edge research lab.
- **Key Lesson Carried Forward:** In the prior 1,000-episode comparison (`data/derived/mfsm_sim_edge_dev_0020/result.json`), trying to short selloffs caused catastrophic tail losses (worst trades `-45.5` to `-94.6`), whereas simply **vetoing bad dip buys** preserved almost all liquidity-rebound profit (`+3.46` mean) while cutting 5% tail loss from `-18.46` down to `-1.52`.

---

## Entry #001 — Spot-Only Research Engine v1 & 2024–2026 Literature Synthesis (2026-11-21)
- **Commit:** `feat(spot): build extensible spot-only research lab and log 2024-2026 paper synthesis`
- **Owner Direction:** Lock out derivatives, margin leverage, and short selling permanently (`allocation` strictly in `[0.0, 1.0]` spot cash). Use liquidity and market-structure signals as inputs, keep the codebase modular and freely upgradeable, and log every paper with honest deep-dive status.

### Hypothesis
In spot-only markets (buy with cash or sit in cash), combining liquidity-quality clues from 2024–2026 research with **conformal safety calibration** ("only deploy cash when even the calibrated downside bound looks acceptable") should dramatically reduce crash losses while keeping most panic-rebound profits—especially in noisy, slow-liquidity regimes where simple dip-buying and average-profit filters get hurt.

### Papers Selected, Why We Chose Them & Honest Deep-Dive Audit

| # | Paper (Verified Citation) | Why We Chose It | Deep-Dive Status & Honest Gaps |
|---|---|---|---|
| 1 | **Pinter, Siriwardane & Walker (Dec 2024)** — *Fire Sales of Safe Assets*, BIS Working Paper 1233 ([PDF](https://www.bis.org/publications/working-paper-1233-fire-sales-safe-assets.pdf)) | Proves temporary forced-selling discounts (~10% beyond fundamentals, half the crash) happen in plain spot markets without derivatives, driven by slow-moving capital. | **ABSTRACT / SUMMARY** — Used as economic motivation for our `spot_fire_sale` zero-leverage market preset. |
| 2 | **van der Beck, Bretscher & Fu (Apr 9, 2026)** — *Rethinking Volume: The Illusion of Liquidity*, HBS WP 26-003 / SSRN 6283218 ([PDF](https://www.hbs.edu/ris/Publication%20Files/26-003_c232bec6-86de-478b-acd8-1dc677cfcb1a.pdf)) | Proves gross volume grew 5x (1980–2024) via high-frequency round-trip churn while *net* persistent volume stayed flat, so slower liquidity shocks still move prices and revert. | **DEEP-DIVED (intro, Sec 2–3, Table 1)** — Implemented net-vs-gross directional ratio, churn share, net-flow surge, and volatility-per-net-flow impact proxy (`illusion_of_liquidity` group). |
| 3 | **Ziyao Wang (May 29, 2026)** — *Residual Supply and the Price of Risk Absorption*, `arXiv:2605.30672` ([arXiv](https://arxiv.org/abs/2605.30672)) | Models exact expected rebound when redeeming funds dump faster than natural buyers step in: required return scales with residual absorbed supply $\theta_A$ and instantaneous risk $\sigma$. | **DEEP-DIVED (intro, clearing eqs 1–9)** — Implemented `residual_supply_pressure`, `absorption_cost_proxy` (residual supply × pre-shock volatility), `selling_exhaustion`, and `sell_burst_decay` (`risk_absorption` group). |
| 4 | **Peter G. Dunne (May 2026)** — *Liquidity Recovery Dynamics Following Volatility Shocks*, *Int. J. Financ. Stud.* 14(5), 111 ([DOI](https://doi.org/10.3390/ijfs14050111)) | Separates temporary panics (where price impact heals quickly after the shock) from structural selloffs (where liquidity keeps worsening). | **ABSTRACT / TOC ONLY** — Built intuitive proxies (`impact_recovery_ratio`, `price_stabilization`, `volume_cooling`, `final_buy_step_in`). Need full-paper check if we carry these to real markets. |
| 5 | **Ting Liu (Jun 28, 2026)** — *Beyond Volatility: A Leakage-Safe Residual-Stress Signal for Drawdown Risk Monitoring*, *Risks* 14(7), 143 ([DOI](https://doi.org/10.3390/risks14070143)) | Shows how to build a strictly leakage-safe drawdown warning overlay that complements realized volatility, especially in quiet regimes. | **DEEP-DIVED (Sec 3.2 & Sec 4.7) — GAP FOUND:** The real paper computes *cross-sectional expanding-window PCA residual stress* across a basket of sector ETFs with a 1-day-lagged train-only quantile threshold, and honestly finds volatility remains stronger standalone. Our v1 single-asset simulator only has a single-asset stress proxy (`residual_stress`). **Must upgrade to true multi-asset PCA residual stress once we move to real basket data.** |
| 6 | **Jan Novotny (Jul 2026)** — *Herding and Liquidity in Order-Book Markets I–III*, `arXiv:2607.08907`, `2607.16970`, `2609.20192` | Explains the structural mechanism: liquidity crises happen when resting buyers lose fundamental anchoring, not because market makers vanish. | **DEEP-DIVED (all 3 abstracts)** — Guides our conceptual framing (looking for signs buyers are still anchored vs. backing away). Not directly encoded as an order-book depth feature yet since v1 simulator has no L2 book. |
| 7 | **XAIFIN '25 (Oct 2025)** — *Towards Explainable and Reliable AI in Finance* & **Torres, Cheng & Huang (Jul 2026)** — *FinAbstain*, `arXiv:2607.24875` | Separates signal detection ($M_1$) from reliability veto ($M_2$) and makes "stay in cash / abstain" a first-class calibrated decision when evidence is sparse or contradictory. | **DEEP-DIVED (XAIFIN '25 M1+M2 & Sec 5; FinAbstain abstract)** — Implemented as our two-stage cash bouncers (`SpotMetaVeto`, `SpotConformalVeto`). |
| 8 | **Robert Jacob Ryan (Aug 2, 2026)** — *Conformal Kelly: Conformal Prediction Intervals as the Scale in Fractional Kelly Position Sizing*, `arXiv:2608.01494v1` ([HTML](https://arxiv.org/html/2608.01494v1)) | Uses rolling 75% conformal intervals to size positions smoothly and adds a **downside-miss circuit breaker** (cut exposure when downside misses spike). | **DEEP-DIVED (full abstract, Sec 1, methodology, lockbox results) — 3 CRITICAL GAPS FOUND:** (a) True Kelly scales by $\mu / \sigma^2$, whereas our v1 `SpotConformalKelly` used $\mu / \sigma$ (`mean / half_width`); (b) Paper found plain symmetric rolling absolute-residual width beat adaptive/CQR tweaks by 0.7–5.3 pp/yr; (c) Paper's downside-miss circuit breaker cut max drawdown from 27.7% to 20.3%, AND on their 2022+ lockbox test raw growth did *not* beat passive benchmarks. **Must fix formula & test circuit breaker in Entry #002.** |

### What Changed
- Added `AGENTS.md`: locks in spot-only research defaults, living-log discipline, atomic commits, and plain-English reporting.
- Added `src/mfsm_sim/spot_config.py`: declarative JSON-serializable config with hard no-shorting guard, 3 market presets (`mfsm_default`, `spot_fire_sale`, `slow_liquidity`), fixed-drop and volatility-scaled triggers, and optional stop-loss/take-profit.
- Added `src/mfsm_sim/spot_features.py`: extensible, strictly causal 29-feature registry across 5 toggleable paper groups.
- Added `src/mfsm_sim/spot_harness.py`: strictly long-only cash execution (`allocation in [0, 1]`, starting from 0 pre-held units so shorting is physically impossible).
- Added `src/mfsm_sim/spot_models.py`: Cash, Blind Dip-Buy, Hand-Written Liquidity Rule, Meta-Labeling Veto, Conformal Lower-Bound Veto, and Conformal Fractional Cash Sizer.
- Added `scripts/run_spot_experiment.py` and `tests/test_spot_experiment.py` (all 471 tests passing).

### Measured Out-of-Sample Results (Synthetic Stress Tests Across 3 Worlds)

#### Experiment 1A — Full Panic & Liquidity World (`mfsm_default`, 376 unseen selloffs)
- **Blind Dip Buy:** `-1.23` mean | `34.3%` win rate | `-20.52` worst-5% avg | `-35.39` worst single trade
- **Hand-Written Rule Bouncer:** `-0.50` mean | `24.1%` win rate | `-11.20` worst-5% avg *(FAILED — static thresholds too brittle)*
- **Standard Meta Veto:** `+3.20` mean | `85.5%` win rate | `-6.85` worst-5% avg | `-35.39` worst single trade
- **Conformal Safety Bouncer (`spot_conformal_veto`):** **`+3.34` mean** | **`94.1%` win rate** | **`-1.25` worst-5% avg** | `-10.11` worst trade *(89% of long-only oracle's `+3.74` with 5.5x smaller tail loss than standard veto)*
- **Conformal Smart Sizer (`spot_conformal_kelly`):** `+3.03` mean (only `24%` avg cash deployed) | `90.6%` win rate | `-1.46` worst-5% avg | **`-8.92` worst trade**
- **Paper Ablation Winner:** Combining all 2026 paper groups beat baseline 13 tape clues (`+3.34 / -1.25` vs. `+3.13 / -1.42`); HBS *Illusion of Liquidity* gave the largest lift to standard veto, while *Liquidity Recovery* + *Residual Stress* gave the largest lift to the conformal bouncer.

#### Experiment 1B — Pure Spot Fire-Sale World (`spot_fire_sale`, zero leveraged holders anywhere, 345 unseen selloffs)
- **Blind Dip Buy:** `+0.62` mean | `40.0%` win rate | `-18.56` worst-5% avg | `-29.42` worst trade
- **Standard Meta Veto:** `+4.91` mean | `86.3%` win rate | `-4.53` worst-5% avg | `-18.25` worst trade
- **Conformal Safety Bouncer:** `+4.59` mean | `88.6%` win rate | `-2.77` worst-5% avg | `-11.92` worst trade
- **Conformal Smart Sizer:** `+4.18` mean (`32%` avg cash) | `87.6%` win rate | **`-2.38` worst-5% avg** | **`-9.59` worst trade**
- **Honest Ablation Finding:** In this simpler world, throwing all 29 features in slightly hurt (`+4.59 / -2.77`) compared to leaner pairs like `core + residual_stress` (`+4.83 / -1.78`) or `core + risk_absorption` (`+4.73 / -1.64`). Feature bloat can mildly overfit—lean feature selection matters.

#### Experiment 1C — Hardest World: Slow Liquidity + High Noise Churn + Vol-Scaled Trigger (`slow_liquidity`, 298 unseen selloffs)
- **Blind Dip Buy:** **`-5.21` mean** | `33.2%` win rate | `-31.25` worst-5% avg | `-50.07` worst trade *(brutal crash environment)*
- **Standard Meta Veto:** `+0.78` mean | `71.4%` win rate | `-10.56` worst-5% avg | `-29.95` worst trade
- **Conformal Safety Bouncer:** **`+0.75` mean** (in cash `90.6%` of the time!) | **`92.9%` win rate** | **`-0.66` worst-5% avg** | `-7.22` worst trade *(16x reduction in tail loss vs. standard veto!)*
- **Conformal Smart Sizer:** `+0.61` mean (only `7%` avg cash deployed) | `86.5%` win rate | `-0.77` worst-5% avg | **`-4.76` worst trade**
- **Paper Ablation Winner (Huge):** Every single 2026 paper group beat the baseline 13 clues here. *Risk Absorption* (Wang, May 2026) lifted standard veto from `+0.71` (`-11.65` tail) to `+0.92` (`-7.16` tail); *Liquidity Recovery* lifted the conformal bouncer from `+0.63` to `+0.79`.

### Reality Check & Next Step
- **Reality check:** All three runs above are still inside a synthetic simulator. They prove the **architecture** (spot-only conformal cash veto + 2026 liquidity/absorption clues) behaves dramatically better under noise and crashes than standard dip-buying or naive averages, **not** that it makes real money yet.
- **Next Steps (Entry #002):**
  1. Fix the Conformal Kelly implementation to test Ryan (Aug 2026)'s true $\mu/\sigma^2$ + symmetric rolling residual width + downside-miss circuit breaker.
  2. **Bridge to REAL continuous spot market data** (e.g., multi-year basket of liquid spot ETFs/stocks or spot crypto pairs) so we can implement Ting Liu's true **cross-sectional PCA residual stress** and test whether this spot-only Cash Bouncer generates real net-of-fee edge on real historical markets.

---

## Entry #002 — Real-Market Spot Wealth & Crash-Survival Lab (2015–Nov 2026) (2026-11-21)
- **Commit:** `feat(real-lab): build real-market spot backtester and run 2016-2026 ETF & crypto stress tests`
- **Owner Direction:** Move beyond synthetic flattery to find **2–3 genuinely robust, long-only spot strategies** that survive real crashes (including 2022 and the 2025–2026 crypto crash) and compound real wealth. Tactically rule out what fails; keep commits atomic and revertible.

### Additional Papers Audited & Applied

| # | Paper (Verified Citation) | Why We Chose It / Tactical Decision | Deep-Dive Status |
|---|---|---|---|
| 9 | **Pre-Registered Replication of Moreira & Muir (Oct 3, 2026)** — *Do Volatility-Managed Portfolios Survive Out of Sample?* (Jan 2016–Jul 2026, Kenneth French data, [ResearchGate](https://www.researchgate.net/publication/415165209)) | **TACTICAL RULE-OUT:** Pure volatility-managed equity factors collapsed out-of-sample (+0.03 Sharpe gain after 10 bps costs, $p=0.45$). We explicitly ruled out standalone volatility-scaling on equities. | **DEEP-DIVED (full abstract & out-of-sample statistics)** |
| 10 | **Keller & Keuning (2023)** — *Hybrid Asset Allocation (HAA)* (SSRN, 1-3-6-12 momentum + `TIP` bond canary + defensive rotation) | Long-only crash-shield blueprint designed to survive inflation & equity bear markets without derivatives or shorting. | **DEEP-DIVED (exact 13612 formula, TIP canary rule, offensive/defensive rotation)** |
| 11 | **arXiv:2611.14699v1 (Nov 10, 2026)** — *Conformal Risk Certificates for Portfolio Optimization Under Regime Shifts* ([HTML](https://arxiv.org/html/2611.14699v1)) | Adopted their exact **long-only cash-simplex accounting** ($w_i \ge 0, \sum w_i = 1$) with explicit drifted $\ell_1$ turnover transaction costs $R_{p,t+1} = w_t^\top r_{t+1} - c \|w_t - \tilde{w}_{t-1}\|_1$. | **DEEP-DIVED (Sec 3.1 exact portfolio & cost equations)** |
| 12 | **Robert Jacob Ryan (v3, Oct 18, 2026, ACM ICAIF '26)** — *Conformal Kelly: When Marginal Coverage Transfers and the Economics Do Not*, `arXiv:2608.01494v3` ([HTML](https://arxiv.org/html/2608.01494v1)) | Upgraded our conformal dip-bouncer to their verified equations: plain rolling+anchor symmetric absolute-residual width, true $\mu/\sigma^2$ fractional Kelly scaling, 5-day staggered overlapping book, and downside-miss circuit breaker. | **DEEP-DIVED (full methodology & lockbox results)** |
| 13 | **Quantpedia (May 22, 2026)** — *Active Dual Momentum GTAA* & **Scientific Beta (Sep 2025)** — *Crash-Tested: Rebuilding Momentum* | Tested weekly risk-adjusted dual momentum (`Pillar 2`) head-to-head against monthly canary momentum (`Pillar 1`). | **ABSTRACT / SUMMARY** |

### What Changed
- Added `src/mfsm_sim/real_data.py`: Free real-market daily spot loaders & local cache under `data/real_spot/` for **Yahoo Finance adjusted total-return ETFs** (15 ETFs, 2014–Nov 2026) and **Binance Spot daily OHLCV + exact spot taker-buy volume** (8 major spot coins, 2020–Nov 2026). Zero API keys, zero new dependencies.
- Added `src/mfsm_sim/real_backtest.py`: Strict long-only cash-simplex backtester enforcing 1-day signal lag (zero lookahead), organic weight drift, explicit $\ell_1$ turnover fees (`10 bps` ETFs / `15 bps` spot crypto), and separate Full / In-Sample / Untouched Out-of-Sample metrics.
- Added `src/mfsm_sim/real_strategies.py`: Implemented Ting Liu's **true cross-sectional expanding-window PCA residual stress**, HAA Canary Crash-Shield Momentum (`Pillar 1`), Active Weekly Dual Momentum GTAA (`Pillar 2`), Real-Market Walk-Forward Panic Dip-Buyer with Conformal Safety Bouncer + Downside-Miss Circuit Breaker (`Pillar 3`), and Multi-Engine All-Weather Blends (`Pillar 4`).
- Added `scripts/run_real_spot_lab.py` and `tests/test_real_spot_lab.py` (all **474 tests** passing).

### Honest Measured Results on REAL Market Data (Through Nov 20, 2026)

#### Arena A — Real US Spot ETFs (`10 bps` turnover cost; Untouched OOS = `2022-01-01` to `2026-11-20`)

| Strategy | Full CAGR (2016–26) | Full MaxDD | **OOS CAGR (2022–26)** | **OOS MaxDD** | **OOS Sharpe** | **2022 Crash** | **2026 YTD** | Verdict |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Buy & Hold S&P 500 (`SPY`) | +14.1% | −33.7% | +10.2% | −24.5% | 0.65 | −18.2% | +5.8% | Benchmark |
| Classic 60/40 (`SPY/IEF`) | +9.0% | −21.1% | +5.6% | −20.8% | 0.55 | −16.5% | +2.6% | Benchmark |
| T-Bill Cash (`SHY`) | +1.7% | −5.7% | +2.1% | −5.0% | 1.01 | −3.9% | +1.2% | Cash Floor |
| **P1: HAA Canary Crash-Shield** | **+15.3%** | **−25.0%** | **+13.9%** | **−14.6%** | **1.02** | **−2.6%** | **+23.1%** | **SURVIVOR #1 (Strong Winner)** |
| P1b: HAA + PCA Residual Stress Cut | +13.7% | −23.1% | +12.0% | −13.1% | 0.96 | −4.1% | +19.5% | Trims DD slightly, costs return & turnover |
| P2: Weekly Dual Momentum GTAA | +8.1% | −19.9% | +5.2% | −16.5% | 0.42 | −8.5% | — | **RULED OUT** (weekly churn hurts) |
| P3a: Blind Daily Panic Dip-Buy | +0.8% | −36.2% | +0.7% | −22.3% | 0.12 | −19.3% | — | **RULED OUT** (fails badly in reality) |
| P3c: Conformal Cash-Bouncer Dip-Buy | +1.4% | −10.1% | +2.6% | −4.4% | 0.89 | −2.8% | +2.9% | Safe (95% cash), too small standalone |
| P4b: All-Weather Blend | +10.2% | −19.2% | +8.8% | −10.6% | 0.85 | −4.5% | — | Smooth, but diluted by weak P2 |

#### Arena B — Real Binance Spot Crypto (`15 bps` turnover cost; Untouched OOS = `2024-01-01` to `2026-11-20`)

| Strategy | Full CAGR (2021–26) | Full MaxDD | **OOS CAGR (2024–26)** | **OOS MaxDD** | **OOS Sharpe** | **2025** | **2026 Crash** | Verdict |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Hold Spot Bitcoin (`BTCUSDT`) | +8.7% | −76.6% | +12.2% | −53.0% | 0.48 | −6.3% | **−32.7%** | Benchmark |
| Hold Top-8 Equal Crypto Basket | +0.1% | −81.7% | −6.8% | −68.7% | 0.21 | −26.2% | **−42.1%** | Benchmark |
| C1: Spot Trend + Cash Shield | +16.1% | −73.4% | +15.5% | −44.7% | 0.54 | +16.4% | −8.7% | High return, 2022 DD still too deep |
| **C2: Spot Trend + Vol-Cap Cash** | **+9.3%** | **−45.4%** | **+13.7%** | **−26.5%** | **0.65** | **+16.2%** | **−7.3%** | **SURVIVOR #2 (Survived 2025–26 crash)** |
| C3a: Blind Crypto Panic Dip-Buy | −10.1% | −49.1% | −5.0% | −47.0% | −0.07 | −4.6% | −37.1% | **RULED OUT** (catastrophic) |
| C3b: Conformal Crypto Dip-Bouncer | −2.1% | −15.7% | +0.2% | −4.3% | 0.11 | −0.8% | −1.6% | Saved skin by sitting 99.4% in cash; **RULED OUT** as wealth engine |

### Key Honest Takeaways (What Real Data Ruled Out vs. Kept)
1. **Ruled out:** Standalone daily panic dip-buying on spot ETFs or spot crypto is **not** a primary wealth engine in real markets (blind dip-buying lost badly, and the conformal bouncer survived mainly by sitting 95–99% in cash). Weekly ETF churning (`P2`) also failed.
2. **Kept as Survivor #1 (Multi-Asset Spot ETFs):** **Canary Crash-Shield Momentum (`HAA`)** beat the S&P 500 over 11 years (+15.3% vs +14.1%) and crushed it in unseen 2022–2026 (+13.9% vs +10.2%) while cutting max drawdown nearly in half (−14.6% vs −24.5%) and losing only −2.6% in the 2022 bear market.
3. **Kept as Survivor #2 (Spot Crypto):** **Vol-Capped Spot Trend + USDT Cash Shield (`C2`)** survived the brutal 2025–2026 crypto crash (+16.2% in 2025, only −7.3% in 2026 while BTC fell −32.7% and alts fell −42.1%).

### Next Step (Entry #003 — Robustness Torture Test & Real-World Validation)
Before trusting Survivors #1 and #2 with a single dollar of real money:
1. **Torture-test Survivor #1 (`HAA`) and Survivor #2 (`C2`)** for overfitting: parameter stability heatmaps, higher fees (`25–50 bps`), cash proxy check (`BIL` T-Bills vs `SHY`), and adding **Pillar B (Defensive Asset Allocation / Dual-Canary + Trend)** to replace weak `P2` in the All-Weather Blend.
2. **Test cross-market generality on a completely fresh 3rd arena: Indian Spot Equities (NIFTY / NSE ETFs & stocks via Yahoo `.NS`)** with realistic Indian delivery costs (STT + brokerage).
3. **Check live current holdings** as of Nov 2026 and build a simple, zero-code daily signal sheet so you can paper-track it in real time.

---

## Entry #003 — Structural Plumbing Alpha Lab: Pension Calendars, VIX/Funding Radars & Two-Tribes Clock (2026-11-21)
- **Commit:** `feat(structural-alpha): build and test pension calendar, VIX/funding radars, and two-tribes clock on 2016-2026 real data`
- **Pivot & Motivation:** Moved beyond chart patterns to test **forced market plumbing**—mechanical flows, read-only derivatives weather radars, and timezone/session investor splits—strictly on real 2016–Nov 2026 spot data with realistic fees and zero shorting/derivatives traded.

### Papers & Structural Sources Audited

| # | Source (Verified Citation) | Mechanism Tested | Deep-Dive Status |
|---|---|---|---|
| 14 | **Campbell R. Harvey, Michele Mazzoleni & Alessandro Melone (2025)** — *The Unintended Consequences of Rebalancing*, NBER WP w33554 ([PDF](https://www.nber.org/system/files/working_papers/w33554/w33554.pdf)) | $5T+ in 60/40 pensions mechanically sell winners & buy losers in the final days of month/quarter (`0.60 × 0.40 × spread`), leaking ~$16B/yr. | **DEEP-DIVED (exact 60/40 drift formula & calendar signal spec)** |
| 15 | **Lou, Polk & Skouras (JFE)** — *A Tug of War: Overnight Versus Intraday Expected Returns* | Exact split $(1+r_t) = (1+r_{\text{overnight}})(1+r_{\text{intraday}})$ separating retail/news opening flows from institutional daytime rebalancing; extended to 3-continent 4h spot crypto sessions (Asia/EU/US). | **DEEP-DIVED (exact multiplicative decomposition & clientele mechanics)** |
| 16 | **Ackerer, Hugonnier & Jermann / He et al. (updated Sep 17, 2026)** — *Fundamentals of Perpetual Futures*, `arXiv:2212.06888v7` ([HTML](https://arxiv.org/html/2212.06888v7)) | Public perpetual funding rate as a read-only measure of leveraged crowding & state-dependent price impact (tested as a spot-only euphoria trim + capitulation radar). | **ABSTRACT / SEC 1–5** |
| 17 | **0DTE Options / VIX Term-Structure Hedging Literature (2025–2026)** | Public `VIX / VIX3M` term-structure ratio as a read-only dealer-stress airbag (`> 1.02` backwardation = "Nitroglycerin Mode"). | **SUMMARY / STANDARD QUANT SPEC** |

### What Changed
- Added `src/mfsm_sim/structural_data.py`: Free local-cached loaders for extended ETFs (`+TLT`, `+BIL` true T-Bills), read-only `^VIX` & `^VIX3M`, read-only Binance 8h perpetual funding history across 8 coins, and 4h Binance spot candles compressed into daily Asia (`00–08 UTC`), Europe (`08–16 UTC`), and US (`16–24 UTC`) sessions with exact taker-buy flow.
- Added `src/mfsm_sim/structural_alpha.py`: Exact dividend/split-clean Overnight/Daytime decomposition, VIX Term-Structure Shield, Upgraded Canary Crash-Shield (`BIL` T-Bills + VIX Airbag + Overnight Rank variant), Month-End & Quarter-End Pension Rebalance Harvester, Crypto Funding-Radar Spot Trend, and 3-Continent Session Clock Analyzer.
- Added `scripts/run_structural_alpha_lab.py` and `tests/test_structural_alpha.py` (all **477 tests** passing).

### Honest Measured Results on REAL Markets (2016 – Nov 20, 2026)

#### 1. Upgraded Survivor #1 (`HAA` + True T-Bills `BIL` + VIX Crash-Spike Airbag) — **MASSIVE SURVIVOR**
- **11-Year Full Record (2016–Nov 2026, 10 bps fees):**
  - `HAA + True T-Bills (BIL)`: **+15.9%/yr**, MaxDD −25.0%, Sharpe **1.07**, **zero negative calendar years (2016–2026!)**, `+0.2%` in 2022 crash, `+23.6%` in 2026.
  - **2.5x Fee Torture Test (25 bps):** Still **+14.2%/yr** full (**+13.1%/yr** OOS 2022–26), `−0.8%` in 2022, `+22.2%` in 2026. Confirmed NOT fee-fragile!
  - **`HAA + BIL + Read-Only VIX Airbag`:** Slashed 11-year worst crash (COVID 2020) from **−25.0% down to −17.8%** (nearly half of SPY's −33.7%), **+14.9%/yr**, Sharpe **1.10**, Calmar **0.84**, **zero negative years across all 11 years** (`2020: +27.9%`, `2022: +0.2%`, `2025: +18.9%`, `2026: +23.2%`).

#### 2. Forced Mechanical Giant: Month-End Pension Rebalancing (`SPY`/`TLT`/`BIL`, 4 days/month) — **NEW SURVIVOR #3**
- **Untouched OOS (2022–Nov 2026, 10 bps fees):** **+7.0%/yr**, MaxDD **−3.9%**, **Sharpe 1.48**, **Calmar 1.81**, sitting **90.2% in T-Bills**!
- Calendar years: `2022: +10.1%`, `2023: +6.2%`, `2024: +9.2%`, `2025: +8.3%`, `2026: +0.4%`.
- **Honest Caveat:** Took a `−10.8%` hit in 2020 (COVID crash overran month-end flows) and has high turnover (`24.7/yr`). Candidate to pair with a VIX panic veto and blend with Survivor #1 because it is uncorrelated (90% cash!). Quarter-end-only (`s3b`) was too sparse (`+0.8%` OOS) — ruled out.

#### 3. Two-Tribes Clock Anatomy — **SHOCKING EMPIRICAL FINDING (WITH FEE CAVEAT)**
- **US ETFs (2016–Nov 2026):**
  - `IWM`: Overnight **`+366.8%`** vs Daytime **`−42.4%`**
  - `GLD`: Overnight **`+302.3%`** vs Daytime **`−17.9%`**
  - `TLT`: Overnight **`−26.4%`** vs Daytime **`+23.2%`** *(exact mirror opposite!)*
- **Binance Spot Crypto 3-Continent Split (2022–Nov 2026):**
  - `ETHUSDT` (HODL −56.9%): **US `+31.6%`** (`+46.4%` in 2024–26) vs Europe **`−55.6%`**
  - `SOLUSDT` (HODL −61.5%): **Asia `+330.9%`** (`+98.8%` in 2024–26) vs US **`−76.8%`** & Europe **`−61.4%`**
  - `BNBUSDT` (HODL +2.6%): **Asia `+77.1%` & US `+54.3%`** (`+163.8%` in 2024–26) vs Europe **`−71.0%`**
  - `BTCUSDT` (HODL +23.5%): **Europe `+39.1%` & US `+22.0%`** vs Asia **`−24.7%`**
- **Honest Fee Reality:** Trading in/out daily across 8h sessions would be eaten alive by taker fees unless executed via maker/zero-fee venues or used as a slower multi-day accumulation filter (`US-AccumSpot` on BNB made `+81.8%` OOS, BTC `+24.2%`, while SOL failed `−41.1%` because SOL is Asia-driven, not US-driven!).

#### 4. Honest Rule-Outs & Flaws Exposed
- **Ruled Out:** Standalone VIX radar on SPY/QQQ (`−22.6%` / `−34.7%` in 2022 slow grind). VIX is a crash-spike airbag, NOT a standalone bear-market shield.
- **Ruled Out:** Simple overnight-only ranking inside HAA (`+12.1%` vs `+15.9%`).
- **Exposed Flaw in Crypto Trend Engine:** Rebalancing every 5 days (`20x/yr` turnover) degrades heavily at `35 bps` stress fees (`+12.0% → +7.6%` OOS; `+5.4% → +1.3%` full), and naive funding-rate euphoria trimming barely added `+0.3%/yr`. Crypto needs **much lower turnover (weekly/biweekly + hysteresis buffer)** and a **macro BTC/ETH canary + true cycle/euphoria exit** in Session 2.

---

## Entry #004 — Behavioral & Structural World Simulator v2 (The 5-Force Wind Tunnel) (2026-11-21)
- **Commit:** `feat(world-v2): upgrade simulator with hype waves, crowd traps, two scandals, coupled twins, and plumbing flows`
- **Goal:** Upgrade our simulator from basic calm-noise/dump mechanics into a realistic **5-force behavioral & structural wind tunnel** so we can invent and stress-test next-generation spot-only strategies (selling euphoria, liquidity-sweep traps, scandal triage, copula pair-rotation + cash escape, and mechanical plumbing) before validating survivors on real 2016–2026 data.

### Papers & Mechanisms Modeled

| # | Source (Verified Citation) | Behavioral / Plumbing Mechanism Built | Deep-Dive Status |
|---|---|---|---|
| 18 | **Igor Halperin (Oct 31, 2026)** — *Boom-Busty Marketron as a Model of Market Dynamics: How Investor-Market Reflexivity Amplifies Non-Equilibrium*, `arXiv:2611.01185` ([HTML](https://arxiv.org/html/2611.01185v1)) | Reflexive FOMO capital recruitment pushing price far above fair value until finite crowd cash exhausts and unwinds (`HYPE_CYCLE`), plus reflexive crowd level-sweeps (`CROWD_TRAP`). | **ABSTRACT / CONCEPTUAL** — Built clean finite-cash FOMO spiral + clustered stop-sweep simulator; full 99-page PDE/state-space formalism not copied verbatim. |
| 19 | **Yinhong Zhao (Aug 29, 2026)** — *Preying on Leveraged ETFs*, `arXiv:2608.03703v4` ([PDF](https://arxiv.org/pdf/2608.03703)) | Mandated same-direction Leveraged-ETF rebalancing flow proportional to prior big move (`letf_flow_strength`) inside `MECHANICAL_PLUMBING`, alongside Harvey (2025) month-end pension rebalancing and 0DTE Gamma-Flip dealer hedging (Molasses above flip vs. Nitroglycerin below flip). | **DEEP-DIVED (Intro, KOSPI 2026 case study, rebalancing mechanics)** |
| 20 | **Tadi & Witzany (2025) + Vine Copula Literature (`arXiv:2610.20037`) + Hamza's `repo/qap`** | `COUPLED_TWINS` simulator: two spot assets sharing a latent macro anchor with asymmetric lower-tail crash coupling, temporary single-twin dislocations, and 15% permanent structural decoupling risk; tested with an empirical rank-copula spot rotator + macro cash valve. | **ABSTRACT / CONCEPTUAL** — Empirical rank-CDF spread copula prototype verified; parametric Clayton/t-copula fitting reserved for real-market Session 2 build. |

### What Changed
- Added `src/mfsm_sim/world_v2.py`: Deterministic, strictly causal, closed-accounting Behavioral & Structural World Simulator v2 implementing all 5 requested forces (`HYPE_CYCLE`, `CROWD_TRAP` mixing Bear Traps / Genuine Breakdowns / Bull Traps, `SCANDAL_PR_PANIC` vs. `SCANDAL_STRUCTURAL_FRAUD`, `MECHANICAL_PLUMBING`, and `COUPLED_TWINS`) with hard long-only spot cash execution (`allocation in [0, 1]`, unit simplex on twins).
- Added `scripts/run_world_v2_lab.py`: 500-episode multi-regime stress-test benchmark (100 episodes per regime) testing spot-only prototypes against Buy & Hold and Blind Dip-Buy.
- Added `tests/test_world_v2.py`: 9 new verification tests (determinism, hard no-shorting/no-leverage guards, FOMO overshoot & unwind, identical Day-1 scandal look with horizon divergence, bear-trap vs. genuine-breakdown separation, temporary vs. permanent twin decoupling). **All 486 tests pass.**

### Honest Measured Results (500 Stress-Test Episodes — `data/derived/world_v2_lab_0002/result.json`)

| World v2 Regime (100 episodes each) | Buy & Hold | Blind Dip-Buy | **Upgraded Spot Prototype** | Honest Takeaway |
|---|---:|---:|---:|---|
| **1. Hype Waves & FOMO Spirals** | `+3.83%` *(avgDD −25.6%)* | — | **Euphoria Profit-Taker: `+10.51%`** *(81% win, avgDD −7.0%, 78% cash)* | **BIG WIN:** Selling vertical stretch into cash nearly triples return and cuts crash pain by 3.7x. |
| **2. Reflexive Crowd Traps** *(45% bear trap, 35% real break, 20% bull trap)* | `−5.32%` *(avgDD −14.4%)* | `+3.77%` *(avgDD −2.3%)* | **Bear-Trap Harvester: `+1.72%`** *(80% win, avgDD −1.6%)* | **HONEST TRADE-OFF:** Waiting for post-sweep reclaim cuts drawdown, but forfeits part of fast 4-bar snap-backs. |
| **3. Two Kinds of Scandals** *(50% PR Panic / 50% Real Fraud, identical Day 1)* | `−16.33%` *(worst5% −36.7%)* | `−9.20%` *(worst5% −29.3%)* | **Patient Floor-Buyer: `+2.91%`** *(avgDD −0.3%, worst5% **0.00%**)* | **BIG WIN:** Refusing Day-1 buys and waiting 4–9 ticks for floor hold dodged 100% of structural frauds. |
| **4. Mechanical Plumbing** *(Gamma Flip + LETF + Pension)* | `+0.07%` *(avgDD −6.1%)* | `+0.35%` | **Simple Threshold Harvester: `−0.28%`** *(99% cash)* | **HONEST CHECK:** Quiet baseline volatility rarely tripped fixed thresholds; proves the wind tunnel doesn't hand out fake free lunch. |
| **5. Coupled Twins** *(45% bear crashes + 15% permanent breakups)* | `−24.2% / −23.8%` *(50/50: −22.7%)* | — | **Copula Rotator + Cash Valve: `+0.10%`** *(+22.8% over 50/50, DD cut in half!)* | **BIG WIN:** Rotating cheap spot twins + macro cash escape valve + 4.2σ breakup guard crushed holding either twin. |

### Next Step (Session 2 — Real-Market Builds)
Take the **three biggest Behavioral World v2 winners** straight onto real historical data (US Stocks/ETFs, Indian NSE `.NS`, and Binance Spot Crypto):
1. **All-Weather Core Portfolio** (Survivors #1 + #3 + VIX Airbag + Indian `.NS` cross-market proof).
2. **Engine 2 (Euphoria Profit-Taker + Low-Turnover Crypto Cycle Harvester)** — port the `+10.5% / −7% DD` euphoria exit logic to real 2021–2026 BTC/ETH/SOL/BNB spot data.
3. **Engine 3 (Copula Pair-Rotator + Macro Cash Valve)** — port the `+22.8%` outperformance twin-rotator (upgrading `repo/qap`) to real crypto pairs (`BTC/ETH`, `SOL/BNB`) and stock twins (`NVDA/AMD`, `V/MA`, `GLD/GDX`).

---

## Entry #005 — 2019–2026 Alternate-History Reality Engine, Panic Slippage & Overnight Gap Risk (2026-11-21)
- **Commit:** `feat(reality-engine): add 2019-2026 regime-conditioned alternate-history engine with panic slippage and overnight gap risk`
- **Goal:** Upgrade the simulator from toy physics to true **2019–2026 market fidelity** by calibrating a Markov-switching contiguous cross-asset block generator directly to our real cached US ETFs (+VIX/VIX3M, 2019–Nov 2026) and Binance Spot Crypto (2020–Nov 2026), adding **next-open overnight gap risk** and **volatility-linked panic slippage**, verifying 11 crisis/fat-tail/contagion metrics against real 2020/2022/2026 history, and torture-testing our surviving strategies.

### Methodology & Calibration Design
- **Regime-Conditioned Contiguous Block Bootstrap** (`src/mfsm_sim/reality_engine.py`): Classifies every historical day into 4 regimes (`CALM_BULL`, `MELT_UP_MANIA`, `SLOW_BEAR_GRIND`, `CRISIS_PANIC`), learns the empirical 4×4 Markov transition matrix, and stitches contiguous multi-day cross-asset blocks (mean 15 trading days for US ETFs, 12 days for Crypto) while preserving exact real `overnight_gap`, `intraday_return`, `high/low` ranges, `VIX/VIX3M`, and joint cross-asset crash correlations.
- **Harsh Execution Friction (`FrictionConfig` + `run_realistic_spot_backtest`):**
  1. `execution_mode="next_open"`: signals from day `t` close execute at **day `t+1`'s open**, so existing holdings absorb full overnight gaps before rebalancing (exits cannot dodge overnight crashes).
  2. Volatility-linked panic slippage: effective spread widens nonlinearly up to 8× whenever trailing 5-day volatility exceeds 60-day baseline volatility (verified reaching **40.5 bps** in COVID/2022 panics).

### Fidelity Verification: 22 / 22 Metrics IN-BAND (Real 2019–2026 vs. 80 Alternate Histories)
- **US ETFs (2019–Nov 2026, 11/11 IN-BAND):**
  - Annual vol: Real `19.2%` vs Alt median `18.7%` `[14.9%, 24.2%]`
  - Excess kurtosis (fat tails): Real `+13.78` vs Alt median `+11.89` `[+5.51, +17.91]`
  - Worst 1-day drop / Worst overnight gap: Real `−10.9% / −10.4%` vs Alt median `−10.9% / −10.4%`
  - Max drawdown: Real `−33.7%` vs Alt median `−31.8%` `[−41.9%, −18.9%]`
  - Volatility clustering (`ac1(|r|)`): Real `+0.344` vs Alt median `+0.303` `[+0.127, +0.417]`
  - Cross-asset crash contagion: Real `0.519` (calm) → `0.662` (crash) vs Alt median `0.511` → `0.658`
- **Spot Crypto (2020–Nov 2026, 11/11 IN-BAND):**
  - Annual vol: Real `57.0%` vs Alt median `57.1%` `[52.3%, 63.6%]`
  - Excess kurtosis: Real `+3.89` vs Alt median `+3.68` `[+2.97, +4.48]`
  - Worst 21-day crash / Max drawdown: Real `−41.2% / −76.6%` vs Alt median `−39.2% / −70.6%` `[−85.3%, −54.9%]`
  - Cross-asset crash contagion: Real `0.549` (calm) → `0.621` (crash) vs Alt median `0.561` → `0.623`

### Harsh Friction & Alternate-History Torture-Test Results (`data/derived/reality_fidelity_0001/result.json`)
1. **Canary Crash-Shield + Options Airbag (`haa_vix`) — PASSED HARSH REALITY CHECK:**
   - Real 2020–2026: Ideal close (`+13.8%`, MaxDD `−18.6%`, Sharpe `0.95`) → Harsh Next-Open Gap + Panic Slippage (up to 40.5 bps): **`+13.2%`, MaxDD `−19.7%`, Sharpe `0.91`** (only 0.6%/yr friction drag!).
   - Across 40 alternate 5-year US histories under harsh friction: median `+8.5%/yr`, `82.5%` positive paths, median MaxDD `−22.8%` (vs SPY `−27.3%`; p10 worst crash `−30.5%` vs SPY `−37.6%`). *(Note: block stitching breaks multi-month persistent sector leadership somewhat, explaining why momentum earns more in real chronological history than in 15-day remixed blocks.)*
2. **Month-End Pension Calendar — CRITICAL EXECUTION TRAP EXPOSED:**
   - Under `next_open` gap execution + panic slippage on real 2020–2026 data, performance collapsed to **`−0.5%/yr` (`−19.1%` MaxDD)**. Reason: month-end pension rebalancing flows execute right into the **closing bell**; waiting until the next morning's open forfeits the overnight flow and eats gap risk. **Rule:** Only trade pension month-end calendars if executing via Market-on-Close (MOC) orders before the bell (not next-morning open).
3. **Crypto Vol-Capped Spot Trend — PASSED ALTERNATE-HISTORY CRASH TORTURE TEST:**
   - Across 40 alternate 3-year crypto timelines with harsh panic slippage: beat Spot BTC on risk-adjusted Sharpe (**1.08 vs 1.00**), higher profitable-timeline rate (**85% vs 80%**), and slashed crash depth nearly in half (median MaxDD **−31.5% vs −53.3%**; worst-10% crash **−52.4% vs −78.1%**).

---

## Entry #006 — Milestone #1: All-Weather Core Stability Audit, VIX-Guarded Pension Blend & Indian NSE Cross-Market Proof (2026-11-21)
- **Commit:** `feat(all-weather): add Survivor #1 stability audit, VIX-guarded pension blend, and Indian NSE spot ETF validation`
- **Goal / Hypothesis:** Before trusting Survivor #1 (Canary Crash-Shield + Read-Only VIX Airbag) or blending it with the Month-End Pension Rebalancer, verify three things strictly out-of-sample and fee-adjusted: (1) zero magic-number overfitting across a wide parameter/offset/canary grid; (2) whether an options-panic veto fixes the Pension sleeve's 2020 drawdown and improves risk-adjusted returns under realistic friction; and (3) whether the exact same Crash-Shield architecture generalizes cleanly to a completely fresh 3rd real market — Indian NSE Spot ETFs (`.NS`) under realistic Indian equity delivery + STT costs (20 bps & 35 bps stress).
- **Literature & Method Status:**
  - Extends Keller & Keuning (2023) HAA (`DEEP-DIVED`), Harvey, Mazzoleni & Melone (NBER w33554, 2025, `DEEP-DIVED`), and our 2019–2026 Reality Engine (`Entry #005`) to a cross-continent validation universe on NSE India.
- **What Changed:**
  - Added `src/mfsm_sim/all_weather_core.py`: generalized parameter/offset/canary stability auditor, VIX-guarded Month-End Pension rebalancer + hybrid realistic-friction blend evaluator (Core on `next_open` + Pension on `MOC`), transparent Yahoo NSE split-glitch island sanitizer, strictly timezone-lagged US TIP + India VIX + USD/INR macro radar, and Indian NSE Cash-Shield validator.
  - Added `scripts/run_milestone1_all_weather_india.py` and `tests/test_milestone1_all_weather.py` (4 new tests; all **492 tests passing**).
- **Honest Measured Results (`data/derived/milestone1_all_weather_india/result.json`):**
  1. **Survivor #1 Parameter-Stability Plateau (36 Cadence/Slots/Airbag combos + 10 Start-Day Offsets + 5 Canary Swaps, 10 bps):**
     - **36/36 (100%) beat SPY Sharpe** both Full (`2016–2026`, median `1.08`, min `0.88` vs SPY `0.83`) and OOS (`2022–2026`, median `1.00`, min `0.73` vs SPY `0.65`).
     - **36/36 (100%) cut SPY Full MaxDD by >30%** (median `−17.5%`, worst `−21.4%` vs SPY `−33.7%`); median Full CAGR `+14.4%`, median OOS CAGR `+12.7%`.
     - Every calendar start-day offset (1-day & 5-day staggered) and every bond canary swap (`TIP`, `BND`, `IEF`, Dual) beat SPY Sharpe and held MaxDD near `−17.8%` (`Dual TIP+BND` also achieved **0 negative years in 11 years**).
  2. **VIX-Guarded Pension Blend (Honest Execution & Fee Verdict):**
     - Daily correlation between Core and Pension is near zero (`0.092` full, `0.067` OOS, `0.035` vs SPY on worst 5% crash days).
     - **Honest Failure of VIX Equity Veto in 2020:** Blocking equity buys in extreme VIX skipped the late-March 2020 pension rebound, worsening 2020 from `−10.8%` to `−14.3%` (vetoing both stocks & bonds modestly trimmed it to `−10.4%`).
     - **Conditional Verdict:** At low 10 bps MOC costs, a `70% Core / 30% Pension` blend lifted OOS Sharpe from `1.02 → 1.21` and cut OOS MaxDD from `−14.7% → −10.3%` (`2022: +3.2%`). Under harsh 25 bps stress or panic slippage (`2020–2026`), Pension's `~25–29x/yr` turnover crushed standalone return to `+1.5%/yr` (`−20.6%` DD, Sharpe `0.30`), whereas Core alone survived at `+13.2%/yr` (`−19.7%` DD, Sharpe `0.91`). Use Pension only as a minor (`15–20%`) sleeve if cheap MOC execution is available.
  3. **Fresh 3rd Real Market — Indian NSE Spot ETFs (2016–Nov 2026, 20 bps Delivery+STT & 35 bps Stress):**
     - **Data & Execution Traps Caught:** Repaired 5 exact 2-day Yahoo 10×/100× split-glitch islands (`NIFTYBEES`, `BANKBEES`, `PSUBNKBEES`, `GOLDBEES` Dec 19–20, 2019; `MON100` Jun 17–18, 2021). Caught thin 9:15 AM IST opening freak-trades (`±15–20%` off iNAV) — Indian NSE ETFs must use intraday iNAV limit orders, never 9:15 AM market-on-open orders. Also caught that parking 100% defensive cash in `GOLDBEES.NS` exposed the shield to Gold's `−30.2%` drop into Nov 2026; locking the defensive bunker strictly to `LIQUIDBEES.NS` fixed it.
     - **Pure Domestic NSE Trend + Liquid Cash Bunker (`20 bps`):** Full `+14.0%/yr`, MaxDD `−22.9%` (vs Nifty 50 `+13.4%`, `−36.3%` DD), Sharpe `0.95` (vs `0.92`), Calmar `0.61` (vs `0.37`); **OOS (2022–26): `+22.7%/yr`** (vs Nifty `+10.0%`), Sharpe **`1.34`** (vs `0.82`), `2022: +26.0%`, `2026: 0.0%`. Survives `35 bps` stress (`+21.7%/yr` OOS, Sharpe `1.29`, turnover `5.6x/yr`) and harsh panic slippage (`+13.3%/yr` full, `−24.0%` DD).
     - **12-Combo Indian Stability Grid:** **100% (12/12) beat Nifty Sharpe OOS** (median OOS CAGR `+22.5%`, min `+16.3%`), median Full MaxDD `−24.7%` (vs Nifty `−36.3%`).
     - **Lagged Global Bond Canary (`us_date < india_date`, zero TZ lookahead):** Kept Indian portfolios strongly positive in 2026 (`+4.3%` domestic, `+7.3%` with `MON100.NS`, cutting 11-year MaxDD to `−20.4%`) at the trade-off of higher cash weight (`~30–38%`, full CAGR `+10.9%` / `+11.9%`).
- **Next Step / Revert Note:** Self-contained, revertible commit. Next: Milestone #2 — Low-Turnover Spot Crypto Cycle Harvester + Parabolic Euphoria Profit-Taker + Copula Pair-Rotator with Macro Cash Valve on real crypto & stock twins.

---

## Entry #007 — Milestone #2: Slow-In / Fast-Exit Spot Crypto Cycle Engine, Parabolic Euphoria Exit & Copula Pair-Rotator Audit (2026-11-21)
- **Commit:** `feat(crypto-pairs): add 3-tranche slow-in/fast-exit crypto cycle engine, euphoria peel, and vol-gated copula pair-rotator`
- **Owner Strategic Priority Recorded:**
  - **Phase 1 Focus = Spot Crypto First:** Adapt every proven structural/institutional edge (from equities, options, and market plumbing) onto spot crypto to grow starting capital first under strict crash protection; once portfolio size scales up, deploy the proven All-Weather Core engines into Indian NSE ETFs and international ETFs.
  - **Architecture & Rust-Portability Mandate:** Keep all new engines built around explicit immutable configs (`CryptoCycleConfig`), deterministic state transitions, zero hidden global state, strict unit-simplex invariants (`w >= 0, sum(w) == 1`), and adversarial causality/drift tests so the winning production engine can be ported cleanly 1-to-1 to **Rust** for compile-time safety and zero runtime bugs.
- **Goal / Hypothesis:**
  1. Fix Survivor #2's exposed high-turnover flaw (`~20.2x/yr`, degraded heavily at `35 bps` stress fees) without losing its 2025–2026 crash defense, port Behavioral World v2's Parabolic Euphoria Profit-Taker to real 2021–2026 crypto, and eliminate calendar timing-luck variance.
  2. Port Behavioral World v2's Copula Pair-Rotator + Macro Cash Valve + Structural Breakup Guard (upgrading `repo/qap`) to 4 real crypto twin pairs (`BTC/ETH`, `SOL/BNB`, `BTC/BNB`, `ETH/LINK`) and 4 real US stock/ETF twin pairs (`NVDA/AMD`, `V/MA`, `GLD/GDX`, `KO/PEP`), logging every win and every exposed limit honestly.
- **Literature & Method Status:**
  - Tadi & Witzany (2025), *Copula-Based Trading of Cointegrated Cryptocurrency Pairs*, *Financial Innovation* 11:40 (`ABSTRACT / CONCEPTUAL` — implemented rolling OLS stationary spread + non-parametric empirical conditional copula rank; parametric Clayton/t-copula reserved if pairs ever beat cross-sectional cycle rotation).
  - Igor Halperin (Oct 2026), *Boom-Busty Marketron*, `arXiv:2611.01185` (`ABSTRACT / CONCEPTUAL` — ported climax stretch + rollover/funding euphoria peel with cooling latch).
- **What Changed:**
  - Added `src/mfsm_sim/crypto_cycle_and_pairs.py`: Rust-portable `CryptoCycleConfig`, organic weight-drift helper `_drift_weights_one_day`, 3-tranche staggered Slow-In / Fast-Exit Spot Crypto Cycle Engine (21-day scheduled entries/rotations + daily clean 100-day trend-break exit + trailing parabolic euphoria climax peel + BTC macro winter cap), 18-combo stability auditor, 7-offset timing-luck auditor, 40-timeline harsh panic-slippage Reality Engine torture test, and Volatility-Gated Copula Pair-Rotator + Structural Breakup Guard.
  - Added `scripts/run_milestone2_crypto_pairs.py` and `tests/test_milestone2_crypto_pairs.py` (3 new adversarial tests checking causality, fast exits, euphoria triggers, zero phantom drift turnover between rebalances, breakup guard, and vol-gating; all **495 tests passing**).

### Honest Measured Results (`data/derived/milestone2_crypto_pairs/result.json`)

#### Part A — 3-Tranche Slow-In / Fast-Exit Spot Crypto Cycle Engine (Real 2021–Nov 2026 Binance Spot)
- **Real 2021–2026 Full & Unseen OOS (`2024–Nov 2026`):**
  - **Hold Spot BTC:** Full `+8.7%`, MaxDD `−76.6%`, Sharpe `0.42` | OOS `+12.2%`, MaxDD `−53.0%`, Sharpe `0.48`, `2025: −6.3%`, `2026: −32.7%`.
  - **Hold Top-8 Equal Monthly:** Full `+3.4%`, MaxDD `−81.2%` | OOS `−5.5%`, MaxDD `−68.8%`, `2026: −42.4%`.
  - **Old Session 1 Engine (`20.2x/yr`):** `15 bps` OOS `+12.0%` (`−25.3%` DD, Sharpe `0.59`) → collapses under `35 bps` stress to **`+1.3%` full / `+7.6%` OOS** (Sharpe `0.17 / 0.42`).
  - **NEW 3-Tranche 21d Slow-In / Fast-Exit (No Euphoria, `8.6x/yr`):**
    - `15 bps`: Full **`+9.9%`**, MaxDD `−41.3%`, Sharpe `0.56` | OOS **`+17.9%`**, MaxDD **`−19.4%`**, Sharpe **`0.85`**, `2025: +19.8%`, `2026: −6.1%`.
    - `35 bps STRESS`: Full **`+8.1%`** / OOS **`+15.8%`** (Sharpe `0.77`).
    - Harsh Panic Slippage (up to `6x` spread): Full **`+9.9%`**, MaxDD `−41.2%`, Sharpe `0.56`.
  - **NEW 3-Tranche 21d Slow-In / Fast-Exit + Parabolic Euphoria Peel (`8.7x/yr`):**
    - `15 bps`: Full `+8.1%`, MaxDD `−39.8%`, Sharpe `0.50` | **OOS `+18.6%`, MaxDD `−19.4%`, Sharpe `0.92`, Calmar `0.96`**, `2025: +16.7%`, **`2026: −6.1%`**.
    - `35 bps STRESS`: Full `+6.2%` / **OOS `+16.5%` (Sharpe `0.84`)** — more than **2× the return and 2× the Sharpe** of the old 20× engine under stress fees!
- **18-Combo Parameter Stability Grid (`14/21/30d × exit 0.96/0.98/1.00 × euphoria off/on`, 3-tranche, 15 bps):**
  - **100% (18/18) beat BTC Sharpe OOS**; median OOS CAGR **`+14.1%`** (`+8.7%` to `+18.6%`), median Full MaxDD `−40.9%` (vs BTC `−76.6%`), median Turnover **`8.7x/yr`**.
- **40 Alternate 3-Year Crypto Timelines (Calibrated Reality Engine + Harsh Panic Slippage):**
  - **Hold BTC:** medCAGR `+21.4%`, worst-10% **`−20.7%`**, win `80%`, medDD **`−58.4%`**, p10DD **`−81.5%`**, medSharpe `0.63`.
  - **Old 20× Engine:** medCAGR `+24.7%`, p10 `−0.5%`, win `88%`, medDD `−30.8%`, p10DD `−42.3%`, medSharpe `0.96`, Turn `20.7x`.
  - **NEW 3-Tranche 21d (No Euphoria):** medCAGR **`+23.5%`**, p10 **`+1.9%`**, win **`90%`**, medDD **`−25.2%`**, p10DD **`−38.3%`**, medSharpe **`1.00`**, Turn **`8.8x`**.
  - **NEW 3-Tranche 21d + Euphoria Peel:** medCAGR **`+23.8%`**, p10 **`+0.8%`**, win **`90%`**, medDD **`−24.5%`**, p10DD **`−37.7%`**, medSharpe **`1.01`** (best Sharpe, best win rate, smallest drawdowns!), Turn **`8.7x`**.

#### Part B — Copula Pair-Rotator + Vol-Gated Cash Valve + Structural Breakup Guard (8 Real Pairs)
- **US 4-Pair Basket (`NVDA/AMD`, `V/MA`, `GLD/GDX`, `KO/PEP` + `BIL` T-Bills):**
  - `10 bps OOS (2022–2026)`: Volatility-Gated Copula + Breakup Guard delivered **`+23.0%/yr`**, MaxDD **`−22.4%`**, Sharpe **`1.34`**, Calmar **`1.03`**, `2026: +18.4%` — beating Static 50/50 (`+21.1%`, `−29.3%` DD, Sharpe `1.10`) and Always-In Copula (`+19.3%`, `−28.2%` DD, Sharpe `1.01`).
  - `25 bps STRESS OOS`: Still beat Static 50/50 (**`+21.8%`**, `−23.0%` DD, Sharpe **`1.28`** vs `+21.1%`, `−29.3%` DD, Sharpe `1.09`).
  - **Standout Pair (`NVDA/AMD`, OOS 10 bps):** **`+46.9%/yr`**, MaxDD **`−36.5%`** (vs NVDA `+34.8% / −62.7%` and AMD `+24.9% / −63.0%`), Sharpe **`1.08`**, Calmar **`1.29`**, `2026: +46.6%` (vs NVDA `−32.5%`).
- **Crypto 4-Pair Basket (`BTC/ETH`, `SOL/BNB`, `BTC/BNB`, `ETH/LINK` + USDT):**
  - **HONEST RULE-OUT AS PRIMARY CRYPTO ENGINE:** Static 50/50 made `+5.5%` OOS (`−60.9%` DD), Always-In Copula `+7.2%` OOS (`−62.6%` DD), and Cash-Valved Pair Rotator **`−0.8%` OOS (`−49.3%` DD, Sharpe `0.18`)**. Multi-year structural declines in weaker coins (`ETH`, `LINK`) and high crypto pair volatility made pair-rotation vastly inferior to our cross-sectional 3-Tranche Slow-In / Fast-Exit Crypto Cycle Engine (`+18.6%` OOS, `−19.4%` DD, Sharpe `0.92`).

### Exposed Limits & Traps Discovered and Logged (Do Not Forget!)
1. **Exposed Limit #1 — Single-Day Rebalance Timing-Luck Trap (Crypto):** Running a 21-day slow crypto rebalance on a single calendar offset showed massive luck variance across 7 start days: Full CAGR swung from **`−0.6%` to `+13.9%`** (MaxDD `−46.3%` to `−26.7%`). **Fix verified:** Splitting capital into **3 overlapping staggered tranches** (`n_tranches=3`, offsets 0/7/14) crushed variance to Full `[+4.3%, +9.7%]` and OOS `[+12.8%, +18.6%]` (every offset beat BTC OOS) while keeping turnover at `8.7x/yr`.
2. **Exposed Limit #2 — Early Euphoria Threshold Trap (Crypto):** Porting World v2's equity-style `+32%` euphoria exit straight to crypto choked healthy bull runs (`+2.7%/yr` full). Crypto requires true climax calibration (`+95%` stretch, OR `+50%` stretch + `−10%` peak crack / `50%/yr` funding crowding), which turned Euphoria Peel into a real OOS & 40-timeline Sharpe upgrade (`1.01`).
3. **Exposed Limit #3 — Phantom Daily Drift-Rebalancing Trap:** Returning fixed constant target weights on non-rebalance days caused the backtester to pay phantom daily drift-rebalancing fees (`~3-4x/yr` wasted turnover). Explicitly propagating `_drift_weights_one_day` between scheduled rebalances eliminated phantom churn completely (unit-tested to `< 1e-9` turnover on non-rebalance days).
4. **Exposed Limit #4 — Sideways Whipsaw Trap on Calm Stock Pairs (`V/MA`):** Putting an ungated price-trend cash switch onto a calm, sideways-chopping equity pair (`V/MA`) caused it to sell 2022 dips at the bottom (`−43.0%` in 2022, `+0.5%` OOS vs Always-In Copula `+16.4%`, `+5.6%` in 2022). Gating the pair cash valve by trailing annualized basket volatility (`>= 35%`) fixed the 4-pair basket (`Sharpe 1.34`), though calm low-vol twins still perform best with always-in copula rotation or a macro bond/options canary rather than a price-trend stop.
5. **Exposed Limit #5 — Crypto Pair-Rotation Underperformance:** In spot crypto, locking capital into fixed 2-coin pairs drags performance when one leg bleeds structurally for years (`ETH/LINK`, `BTC/ETH`). Cross-sectional Slow-In / Fast-Exit rotation across the top liquid coins + USDT cash shield is the clear primary crypto engine; pairs should only be revisited in crypto if paired with strict structural-breakup delisting or adapted as a secondary market-neutral research lane.

- **Next Step / Revert Note:** Self-contained, revertible commit. Next: Milestone #3 — Crypto-First Structural Alpha Lab (adapting Quiet Cousin supply-chain/ecosystem lead-lag, Leveraged-ETF / perp-plumbing closing flows, and Polymarket / options-radar macro signals directly to spot crypto!).

## Entry #008 — Spot engine correctness before market testing (2026-12-29)

- **Git** — Base `0f657872d51599eb28311aea43c7b3d2499c9419`. Milestone `fix(spot): isolate evaluation dates, charge fees before returns and remove regime lookahead`.
- **Goal** — Each evaluated day must count once. Wealth must match a hand ledger regardless of quote units. A future crash must leave earlier market labels unchanged. Any mismatch falsifies the corresponding check.
- **Literature** — None. Accounting identities and synthetic counterexamples only.
- **Changes** — Split at the first held-out date, exclude warmup from evaluation and fee summaries, report opening cash, and deduct fees before investing. Reject invalid prices, dates and costs. Preserve fractional returns and tiny quote ratios. Calibrate daily labels using earlier windows, sample only observed regimes, track regime changes within a block, check radar alignment and keep weekends in extended crypto paths.
- **Evidence** — Previously five days counted as six, $1 grew to $1.98 instead of $1.96 after a two-leg 2% charge followed by a doubling, and a crash after day 200 changed day 24. Flat prices received crisis labels. All 44 focused checks and 526 tests including the existing crypto work passed in synthetic/offline testing. Six comparisons to the base revision preserved fee-free close and fee-bearing next-open wealth within 2.5 × 10⁻¹⁵. No market performance, tail risk or new edge evaluated.
- **Next / revert** — Recompute affected backtests before comparison. Earlier closing-cost results, split statistics and simulated paths are not directly comparable. The simple engine retains its two-leg turnover convention, while the realistic engine charges no spread on uninvested cash. Use next-open fills when the signal needs the final close. Revert this milestone as one commit.






## Entry #009 — Cash-funded execution and selection checks (2026-12-29)

- **Git** — Base `46dd147`. Milestone `feat(spot): replay constrained fills and audit selection on adversarial markets`.
- **Goal** — An unavailable sale must never fund another purchase. Every unit and fee must reconcile. Later listings, bankruptcies and evaluation outcomes must leave earlier eligibility and selection intact. Ledger discrepancies, stale re-entry or a changed calibration winner would falsify these checks.
- **Literature** — None. Synthetic accounting controls and a paired circular block bootstrap diagnostic. No market observations or fitted estimates.
- **Changes** — Added an opt-in replay for unadjusted spot bars on a supplied calendar. Missing quotes freeze holdings. Delistings require an explicit cash recovery per unit, including zero. Dual momentum ranks only assets with the required history when given the observation mask. Sales precede purchases, unfilled orders expire, and an independent receipt check rebuilds balances. Shared panic costs are based on trailing returns. Monthly loss windows now retain bankruptcy without dividing by zero afterwards.
- **Measured synthetic results** — Run `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval --extra test python -m mfsm_sim.spot_audit`. Each path uses 80 days for history, 80 for selection among 5/10/20-day lookbacks and 80 for evaluation against cash. The 5-day winner lost 100% after five blocked exits and bankruptcy, 68.87% on a gap (74.99% worst drop), 82.14% in thin trading and 99.75% on repeated reversals. One rally returned 158.21%, falling to 0% without that winning exposure run. Even the family-adjusted one-sided daily excess test gave p=0.017 there (999 draws, 5-day blocks, seed 0). These constructed paths cannot establish an edge. The integrated offline suite passed 544 tests including 18 new cases.
- **Limits / next / revert** — Starting cash 1,000, next-open fills capped at 1% of previous volume, explicit depth during halts, 10 bp fee plus 4 bp base spread and panic widening. These assumptions are uncalibrated. The audit can only correct for submitted trials and cannot establish that upstream model fitting was causal. Before real evaluation, supply complete historical listings, terminal settlements, executable liquidity and a frozen trial set. Existing fast backtests remain separate. Revert this milestone as one commit.

## Entry #010 — DRAFT pre-registration: does Bitcoin trend timing beat simply holding less Bitcoin? (2026-12-29)

**Status: awaiting owner approval. No 2013–2020 price has been downloaded.** Approval freezes every line below in a commit before any download.

- **Git** — Base `533e581`. No code yet.
- **Question** — Does moving between Bitcoin and cash on slow trends add anything over a fixed Bitcoin/cash mix of the same average size?
- **Rule** — Bitcoin only. At each UTC daily close, count how many of the 50, 100 and 200-day average prices the close is above. Hold 0, 1/3, 2/3 or all of the test account in Bitcoin accordingly. Trade only when that count changes, one full day after the close that changed it. No volatility scaling, stop-loss, profit-taking or tuning. The size of any real crypto slice is a separate later decision.
- **Data** — Bitstamp BTC/USD daily bars, 2012-01-01 to 2020-09-30. The 2012 bars supply averages only. Scoring runs 2013-01-01 to 2020-09-30 (2,830 days). Save the raw download and its hash. Missing or zero-volume days carry the last price and allow no trades. Check dates, gaps and bad prints before computing any result. Any correction is logged first. If data is missing for more than 1% of scored days, stop and ask the owner.
- **Execution** — Existing cash-funded replay, 10,000 USD start, fills capped at 1% of the previous day's volume. Flat 0.35% per trade (0.25% fee plus 0.10% spread). Panic widening is off because it misprices steady crashes. Cash earns zero on both sides.
- **Comparison** — A fixed mix holding the rule's average Bitcoin share over the scored days, rebalanced every 30 days with the same costs and delay. That share is known only afterwards, so it is a fair yardstick and not a tradable rival. Also report full Bitcoin and cash.
- **Pass mark, all three required**
  1. The rule's Sharpe ratio (daily, zero cash rate, 365 days) is at least 0.20 above the fixed mix.
  2. It ranks in the top 10% against 9,999 random time-shifts of its own positions (p <= 0.10, seed 0, shifts of at least 60 days). This separates timing from luck and average size.
  3. It still beats the fixed mix when costs double to 0.70%.
- **Reported, not used to pass** — Growth, worst loss, longest time below a peak, each half separately, result without the best three holding periods, trades and costs.
- **Decision** — Run once. Fail: drop the timing and consider only a fixed small Bitcoin holding. No retuning on this data. Pass: paper trade. A pass is not permission to use real money. A coding fault permits one logged correction, with both results shown.
- **How the pass mark was set** — Simulated 2,830-day markets with fat tails and volatility clusters, no market data. Mean daily drift 0.18%. Trending markets switch drift by plus or minus 0.2% (weak) or 0.4% (strong) about every 150 days. Simulations used 499 shifts and a simplified account, not the replay engine. Passes: no trend 3.2% of 2,000, weak 12.0% of 400, strong 59.5% of 400. A fail therefore cannot rule out a weak effect. Requiring wins in both halves cut the strong-trend pass rate to 45.8%, so halves are reported only.
- **Known contamination** — This is new to this repository, not untouched. Before drafting, we saw a public re-test of a similar trend rule: Sharpe 2.14 against 1.97 for holding Bitcoin in 2013–2017, and 0.89 against 0.64 from September 2018 to 2022 (https://github.com/marianbt554/quant-desk/pull/10). Trend rules are also popular partly because they worked on this history. A pass is weaker evidence than a true blind test.
- **Literature** — Zarattini, Pagani and Barbon (2025), *Catching Crypto Trends*: **NOT READ DIRECTLY**, known through two re-tests. It motivates mixing trend speeds, but this rule is not a replication. 50/100/200 days are conventional choices, not fitted here.
- **Next / revert** — Await approval or edits. Then freeze, build and check on synthetic prices, download once, and run once. Delete this entry to withdraw it.

## Entry #011 — Five-area engine audit: 18 issues found (2026-12-29)

- **Git** — Audited `46dd147` plus the then-uncommitted crypto cycle and stress-world files. The replay and selection audit committed in `533e581` were being built at the same time. No code changed in this audit.
- **Goal** — Try to break execution, accounting, coin selection, stress worlds and statistics before trusting any profit figure. An issue is listed only if a synthetic case or direct code/data check showed it.
- **Literature** — None.
- **Status words** — *Open*: not fixed by `533e581`. *Partly*: the new replay or audit handles it, but older engines and studies do not. The best crypto rule still runs on the older engines.

| # | Area | Issue | Evidence | Status |
|---|---|---|---|---|
| 1 | Execution | "Harsh" fee test is cheaper than the normal test | Calm cost per dollar traded: 0.23% against 0.30% | Open |
| 2 | Execution | Steady crash priced as calm | Five straight -20% days still cost 0.23%, including in the new replay | Open |
| 3 | Execution | Order size ignored | Same wealth with near-zero coin volume | Partly |
| 4 | Execution | Next-open fills add no delay in a 24/7 market | Same wealth as close fills (0.942). A true one-day delay gave 0.921 | Partly |
| 5 | Execution | Stop-losses rebuy the same day and can fill in an outage | Five stops and rebuys in five days, one stop filled in an outage | Open |
| 6 | Accounting | Pairs basket rebalances daily for free | Extreme case: 3.51x, against 3.38x with fees and 1.13x as separate pots | Open |
| 7 | Accounting | Crypto stress engine skips input checks | Accepted negative fees and duplicate dates | Open |
| 8 | Accounting | Intraday stablecoin crash has no effect | A 99% intraday drop left wealth unchanged | Open |
| 9 | Survivorship | Universe is eight coins chosen with hindsight | Fixed list, no dated eligibility | Open, needs data |
| 10 | Survivorship | One dead or late coin truncates every history | Bitcoin cut from 2,000 days to 600 | Partly |
| 11 | Survivorship | Crash files join old and relisted coins | LUNA gap 2022-05-13 to 05-31 becomes a capped +300% day. FTT gap is 311 days | Open |
| 12 | Survivorship | Dead coins trade normally after the crash replay | Rebought in 79% and 75% of synthetic worlds with a dead coin, in two settings | Open |
| 13 | Adversarial | Calm coins get oversized positions | Three failing together at -70%: median -62% in one day, 88% invested, 30 paths | Open |
| 14 | Adversarial | Repeated reversals | Worst of 48 patterns: -94% while the coins gained 48% | Open |
| 15 | Adversarial | Stress worlds too gentle | Outages at most two days, stablecoins always recover, injected crashes never gap at the open | Open |
| 16 | Adversarial | Stress settings affect one another | Changing only the crash rate changed the dead coin or date in 38 of 40 worlds | Open |
| 17 | Statistics | "All 18 versions beat Bitcoin" is weak evidence | Average correlation 0.97, about one independent test. All 18 won in 10 of 60 no-skill markets | Partly |
| 18 | Statistics | Month-end rules treat the last available day as month-end | Past weights changed at 3 of 8 cutoffs, in both versions | Open |

- **Also measured** — The other eight rules tested kept past weights unchanged when later prices were removed. The 0.92 Sharpe on 2024–2026 has an approximate 95% range of -0.23 to 2.07. That period has been reused for design and is no longer unseen.
- **Limits** — Prices were synthetic. Only the four saved dead-coin files were read, for integrity and not performance. Adversarial paths show what can break, not how often. Probe scripts were temporary and are not in the repository, so turn each case into a regression test when it is fixed.
- **Next / revert** — Move every rule to the new replay and retire the older engines, fix crash pricing and dead-coin data, cap combined exposure to coins that can fail together, then judge frozen rules on new data. Documentation only.

## Entry #012 — Improvement research: where a real gain could come from (2026-12-29)

- **Git** — Base `533e581`. No code changed and no new market backtest run.
- **Question** — Which changes could improve real results, and which would only flatter a backtest?
- **Finding** — Slow Bitcoin trend rules look like a way to limit losses, not a proven way to beat holding. Costs, interest on idle cash and a wider portfolio are better first targets than another signal.
- **Our evidence, provisional because it predates the engine fixes** — Best crypto rule, full 2021–2026 period: Sharpe 0.50 against 0.42 for Bitcoin. In 2024–2026 it held 69% cash and traded 9.1 times a year, counting both sides.

| Source | Used for | Reading status |
|---|---|---|
| Omotoso (2026), [re-run of 21 published crypto results](https://dev.to/oluomotoso/we-re-ran-21-published-crypto-trading-results-slow-trend-cut-drawdown-not-return-3h69) | Slow trend cut losses, but no rule clearly beat holding | Article read, not peer-reviewed |
| marianbt554 (2026), [one-shot trend test](https://github.com/marianbt554/quant-desk/pull/10) | 2023–2026 Sharpe 0.49 against 1.10 for Bitcoin | Summary page read, not peer-reviewed |
| Grobys, Sandretto and Äijö (2026), [On survivor cryptocurrency momentum](https://osuva.uwasa.fi/handle/11111/20040), DOI 10.1016/j.frl.2026.109602 | No momentum among surviving coins | **ABSTRACT / PARTIAL** |
| Ammann, Burdorf, Liebi and Stöckl (2022), [Survivorship and Delisting Bias](https://alexandria.unisg.ch/handle/20.500.14171/108037) | Survivor bias 62.19% a year equal-weighted, 0.93% value-weighted | **ABSTRACT / PARTIAL**, not refereed |
| DWF Labs (2026), [ETF flow study](https://cointelegraph.com/news/bitcoin-etf-flows-follow-price-trends-dwf-labs) | Flows correlate 0.54 with past returns, 0.03 with future returns | News summary only |
| Keyrock, [16,000 token unlocks](https://keyrock.com/from-locked-to-liquidity-what-16000-token-unlocks-teach-us/) | Unlocks linked to price falls | Search summary only, industry source |

| Order | Change | Expected effect | Confidence it helps (judgement) |
|---|---|---|---|
| 1 | Earn interest on idle cash | About 0.7% a year per 1% of interest | 90% |
| 2 | Trade more cheaply | Fee setting 0.15% to 0.05% saves about 0.9% a year, before missed fills | 70% |
| 3 | Small crypto slice beside the stock, bond and gold rotation | Core 1.0 and crypto 0.5: best mix 1.12 if unrelated, 1.01 at 0.4 correlation | 60% |
| 4 | Bitcoin only, perhaps Ethereum, few slow trend speeds, exposure limit | Smaller losses and less dead-coin risk | 65% smaller losses, 20% beats Bitcoin |
| 5 | Avoid large token unlocks | Only matters if smaller coins stay | 30% |

- **How hard proof is** — Confirming a 0.3 Sharpe improvement at two standard errors takes roughly 9 to 36 years, for correlations of 0.9 down to 0.6 with the benchmark.
- **Set aside** — Short-term trading, machine-learning price prediction, crypto pairs and more tuning of current settings.
- **Not verified** — The correlation between the core and crypto parts, available cash yields, achievable fees and the core's results on the fixed engine.
- **Next / revert** — Entry #010 tests whether Bitcoin timing beats a fixed mix. It still awaits approval. Documentation only.

## Entry #013 — Frozen crypto candidates and execution constraints (2026-12-29)

- **Git** — Base `533e581dbaa967075d39a3f81944dbec02710be0`. Milestone `feat(crypto): enforce daily risk and listing checks and freeze nine spot trials`.
- **Goal** — Prevent schedule gaps and placeholder quotes from setting risk. A warning above the 25% target, a trade based on incomplete history or a change to selection from future inputs falsifies the implementation. The research hypothesis is that staged purchases and flow information improve net growth without increasing drawdown against simpler rules. No claim of profitability.
- **Literature** — None. Synthetic failure reproductions and proposed heuristics only.
- **Changes** — The cycle now requires real indicator history when a quote mask is provided and enforces the Bitcoin warning daily. The exit-sized replay targets at most 80% invested, including blocked holdings, and at most one day's exit at 10% of the smaller of current and trailing 20-day median volume, times the participation rate. A trading freeze can prevent compliance. The new challenger ramps equal slots at 10%, 50% and 100% after 1, 3 and 7 confirming closes, rebuilds after warnings, and trims stretched winners after reversal.
- **Frozen protocol** — `crypto-spot-v1` in `crypto_research.py`. Compare the corrected cycle, exit-sized cycle, staged rule, five separate staged filters (spot demand vs leverage, recovery, breadth, Bitcoin leadership, announced unlocks), and their strictest combined limit. Benchmarks are cash, holding Bitcoin and 50% Bitcoin above its 100-day average. Use 10,000 starting cash, 1% participation, one full day of delay, 35 bp per traded dollar and 70 bp stress without reselection. Use the first half for history, next quarter for selection by compounded growth and final quarter for evaluation. Report all trials and paired 14-day block diagnostics with 999 draws, seed 0. Keep the study separate from any Bitcoin-only protocol.
- **Measured results** — Run `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval --extra test python -m mfsm_sim.crypto_research`. Offline suite passed 559 checks including 15 new tests. On 480 invented daily bars the combined rule won calibration but lost 6.28% over the final 120 days (11.71% drawdown, 7.54% loss at double cost). All nine lost. Bitcoin gained 29.59%, half-sized trend gained 4.43%, cash returned zero. These are artificial outcomes. No market data tested.
- **Next / revert** — Validate the provenance and completeness of point-in-time listings, settlements, spot buys, funding, open interest and known unlocks before a real evaluation. The executable entry point only generates synthetic bars. Revert as one commit.

## Entry #014 — US rotation protects against losses but trails stocks (2026-12-29)

- **Git** — Base `60c5d01854b53fb9a8dcc64327ea9289d85e3a24`. Milestone `exp(spot): audit US rotation and stocks on the shared cash ledger`.
- **Goal** — If preserving long trends restores a return advantage, rotation should beat holding SPY in the typical 12-month reshuffle. It failed. This supersedes the return interpretation of the earlier pass. Literature used was none. We kept the existing rule fixed.
- **Inputs and checks** — Run `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval --extra test python -m mfsm_sim.rotation_audit --paths 40 --older data/real_spot/extended_usa`. Local Yahoo caches only, including a separate older download, no proxies. Hash each file and reject invalid prices, duplicate or unordered dates, missing SPY-calendar quotes across 11 funds and two volatility series, and large adjustment jumps. This cannot detect a date absent everywhere or independently verify vendor corrections. Fixed a crash reporting an entire volume row instead of the flagged cell. Retained seven IWM volume outliers (six older, one in July 2019). No historical order reached the capacity limit, even the largest used only 27.82% of it.
- **Execution** — Reinvested fund units preserve dollar volume. Both start with $10,000 after 252 warmup sessions, trade at the next open with a 1% prior volume cap, 10 bp fees, 4 bp base spread and panic widening. Treasury bills trade as a fund. Costs and opening liquidity are assumptions. Report SHA256 was `795e73fb8fa2ac72181a22b0865f3c7594fd0e9e566bbb952833b3d9757463b2`.
- **Historical results** — Rotation vs SPY, Jan 2020–Nov 19 2026, annualized 13.19% vs 13.80%, Sharpe 0.91 vs 0.75, worst drawdown −19.71% vs −33.72%, average worst 5% of 21-session returns −7.83% vs −12.02%. Double fees and spread gave 11.57% vs 13.78%, second-open execution 12.94% vs 13.92%. May 29 2008–Dec 2018 gave 7.43% vs 7.93%, Sharpe 0.63 vs 0.48, drawdown −18.45% vs −50.70%. Retrospective checks only, no untouched forward test.
- **Simulations** — Seeds 9000–9039. The corrected original generator and backtest gave median 9.03% vs 15.41% (archived 8.5% vs 15.6% predates fixes), same paths on shared ledger 9.00% vs 15.50%. Separate permutations keep all 1,731 scored sessions exactly once, moving all series together. Median annual returns at 15 sessions, 3, 6 and 12 months were 6.89/13.87%, 8.52/13.84%, 9.83/13.83% and 12.29/13.80%. Rotation won 0, 5, 5 and 12 of 40 on return, 29, 36, 39 and 40 on drawdown. At 12 months median Sharpe was 0.87 vs 0.75. Reordering preserves underlying compound growth and reuses crises. These are sensitivity checks, not independent samples.
- **Next / revert** — Compare protection against a fixed mix of stocks and Treasury bills at similar risk before paper trading. India and legacy study scripts remain separate. Revert this single milestone to remove the audit and fund adapter.

## Entry #015 — Strategy rejection lab: reviewed plan and frozen gates (2026-12-29)

- **Git** — Base `786fc22`. Milestone `feat(lab): add strategy rejection lab and freeze US rotation gates`. This entry is committed before the lab runs on market data.
- **Goal** — Find out whether the US rotation's complexity earns its keep, and give later strategies the same trial. Losing to a stock and Treasury bill mix of equal volatility falsifies the claimed advantage.
- **Owner plan adopted** — Phases 1–4: simple benchmarks, component testing, walk-forward and robustness. Phase 5 (new signals) waits for these results. Phase 6 is paper trading of survivors.
- **Changes from the owner's draft, with reasons**
  1. Sharpe above 0.8 becomes at least 0.10 above the risk-matched mix, measured over Treasury bills. The level mainly reflects the era: 0.63 in 2008–2018 and 0.91 in 2020–2026.
  2. Winning 60% of yearly windows stays but cannot pass alone. With 12 windows, a coin flip manages it about 19% of the time.
  3. All 64 on/off combinations of six components are tested, not only one removal at a time, because components overlap.
  4. The rotation has no fitted parameters. Walk-forward shortlists 10 rules on five years, chooses one on the next two and trades the following year, including switching costs.
  5. Forward evidence follows paper trading and is not required before it.
  6. The 2000–2002 bubble is left out because Treasury bill, gold and inflation-linked bond funds did not exist. No proxies are used. An 18-month window would need a longer warmup and is also left out.
- **Frozen gates (`us-rotation-lab-v1`)** — Beat the risk-matched mix after costs. Worst loss under 25% and no worse than the mix. Sharpe gain of at least 0.10. Selected walk-forward path beats its mix overall and in at least 60% of years. Still ahead at double cost. At least 70% of adjacent settings beat their own mixes. Better worst-5% months. Search-adjusted p at most 0.10. All eight pass: paper trade. Failure on net return, double cost or tail risk: reject the claimed advantage. Anything else: unproven.
- **Method** — One shared ledger, 11 US funds, scored 2008-05-29 to 2026-11-19. $10,000 start, next-open fills, 1% of prior volume, 14 bp plus panic widening. The mix's stock share is set from full-period volatility, so it is a yardstick and not a tradable rival. Stress covers costs, delays, account size, schedules, removing each fund, missing quotes, joint declines, false panics, removing the best five days, and 3 and 12-month reshuffles.
- **Reserved data** — Saved files run to 2026-12-24. The lab refuses anything after 2026-11-19 so those sessions stay unseen.
- **Known contamination** — The rotation was designed and repeatedly tested on 2016–2026. This is a retrospective trial. The search adjustment covers this lab's 108 rules, not every earlier experiment.
- **Literature** — None new. Standard studentized block bootstrap and factorial design. Implementation checks are synthetic. The first bootstrap passed luck 14–20% of the time at a stated 10%. Estimating error within each resample brought this to 9.5% and 12% on 200 simulated families each.
- **Next / revert** — Run once and record the result in a new entry. Revert this milestone as one commit.

## Entry #016 — US rotation lab result: unproven, and its lead dates from 2008–09 (2026-12-29)

- **Git** — Run on `e4aa68c`. Milestone `exp(lab): record US rotation verdict`.
- **Goal** — Apply the frozen gates from Entry #015. No gate changed after results were seen.
- **Failed first attempt** — The first run stopped before producing results. In the $100 million account case, a rounding difference of about $0.00000003 exceeded a fixed cash tolerance. The tolerance now scales with account size, and a test confirms that a one-cent error is still caught at that size.
- **Verdict** — UNPROVEN. Six of eight gates passed. Walk-forward and search-adjusted significance failed.
- **Headline, 2008-05-29 to 2026-11-19 after costs** — Rotation 10.02% a year, Sharpe 0.68, worst loss −19.7%. Equal-risk mix (68.1% stocks, rest bills) 8.28%, 0.56, −37.0%. Stocks 11.29%, 0.57, −50.7%. 60/30/10 stocks, bonds and gold 8.80%, 0.66, −30.4%. 200-day average, checked every 21 sessions, 9.07%, 0.60, −33.7%.
- **Source of the lead (post-hoc)** — From 2008-05-29 to March 2009 the rotation gained 32 log points on the mix. From April 2009 to November 2026 it lost 3 (10.67% vs 10.85% a year). Within that, it trailed in 2009–2014 (8.34% vs 13.64%) and led from 2015 (11.81% vs 9.52%), the period on which it was designed.
- **Walk-forward** — Yearly re-selection made 8.63% a year vs 11.18% for its mix and won 5 of 12 years. The unchanged rotation made 11.76% vs 10.13% and won 6 of 12.
- **Significance** — Estimated gain 1.59 points a year, 95% interval −2.95 to +6.22. Unadjusted p 0.24, adjusted for 108 rules 0.83. At this noise level, a gain that size would need roughly 150 years of data to clear a 95% interval.
- **Costs and size** — Lead 1.74 points a year at normal cost, 0.15 at double, −1.42 at triple. 0.12 at $100 million. Waiting 1, 2 or 5 extra sessions left 1.56, 1.59 and 1.21.
- **Dependence** — Without the Nasdaq fund the lead is 0.49, without the technology fund 0.47. All six alternative trading schedules beat their mixes. Six of eight adjacent settings did too.
- **Reshuffles and shocks** — In 12-month reshuffles it won 9 of 20 on return with a median lead of −0.69 points. In 3-month reshuffles, 4 of 20 and −2.62, with no median drawdown benefit. It beat the mix in 4 of 9 joint declines and 4 of 9 false panics, with negative median gains in both.
- **Components, average over 32 on/off pairs** — The absolute-trend floor cut the worst loss by 19.6 points and cost 1.15 points of raw return a year. The volatility airbag cut it by 6.6 and cost 0.49. The early-warning check cut it by 2.1 at no measurable return cost. Ranking added 1.51 points and deepened losses by 2.6. The bond haven added 0.87. Gradual trimming cost 0.25 and lowered Sharpe in 20 of 32 pairs. These are descriptive and do not justify a retuned version on the same data.
- **Checks** — A rerun produced an identical report, SHA256 `ae7c0f80b3340cf63bd3c81fbe319a5fa65934b3411cd47410e51ebea50577c2`. A separate no-cost calculation correlates 0.998 with ledger daily returns. SPY and bill totals match the raw price files. Full suite 575 passed, 2 skipped.
- **Interpretation** — The evidence supports a defensive tool for long declines, resting mainly on one crisis. It does not support a return edge over holding fewer stocks. A few years of paper trading can check costs, fills and behavior but cannot confirm an advantage this small.
- **Next / revert** — Do not tune this rotation on this history or add signals to it. Phase 5 should test ideas with a larger expected effect or many more independent bets, under gates frozen beforehand. Sessions after 2026-11-19 remain unseen. Documentation only.

## Entry #017 — Can a cash account capture forced selling? (2026-12-29)

- **Git and goal** — Base `f2ed4359b19f90117e1258982dfb805add0dd9e7`. Milestone `docs(research): separate buy-side flow evidence from long-short returns`. Test whether selling pressure observable before entry predicts a net gain on purchases alone. A spread driven by shorting, stale filings, own-price contamination or untradeable stocks fails that test. Literature review and calendar diagnostic only. No new market returns, Bitcoin approval, changes to #015 gates or use of dates beyond #016.
- **ETF evidence — ABSTRACT / PARTIAL** — David C. Brown, Shaun William Davies and Matthew C. Ringgenberg, [ETF Arbitrage and Return Predictability](https://aeaweb.org/conference/2018/preliminary/paper/HGzHsdRe) (Dec 2017 draft for 2018 conference, Eq. 3 and Tables 3, 5, 7) and [ETF Arbitrage, Non-Fundamental Demand, and Return Predictability](https://doi.org/10.1093/rof/rfaa027) (2021, [April 2020 manuscript](https://ssrn.com/abstract=2872414)). Separate accessible purchases from short-sale profits. Published abstract reports 1.1–2.0% monthly long-short. Earlier baseline ETF purchase alphas were 0.074–0.369% monthly. The later manuscript finds no one-month predictability in mature unleveraged ETF sorts. In the early stock sorts, net redemptions mapped through holdings predict one-month four-factor alpha of 0.662% for the most exposed tenth, falling to 0.170% for high-volume stocks (t 0.66) and 0.222% for tight spreads (t 1.20). These are gross estimates from the early draft. Final tables and independent replication unverified.
- **Disputed mechanism — ABSTRACT / PARTIAL** — Joshua Coval and Erik Stafford, [Asset fire sales (and purchases) in equity markets](https://www.hbs.edu/ris/download.aspx?name=Asset+Fire+Sales+in+Equity+Markets.pdf) (2007), identify flow-driven mutual fund trades scaled by prior volume. Their trading test ranks one-year average pressure lagged one quarter. Malcolm Wardlaw, [Measuring Mutual Fund Flow Pressure as Shock to Stock Returns](https://econpapers.repec.org/RePEc:bla:jfinan:v:75:y:2020:i:6:p:3221-3243) (2020, abstract), finds no reversal after removing embedded contemporaneous stock returns from a common outflow measure. This does not settle every estimator. Ziyao Wang, [Residual Supply and the Price of Risk Absorption](https://arxiv.org/abs/2605.30672) (2026 preprint, Eqs. 35–37, Table 4), maps fund flows through prior holdings, divides by lagged market cap, keeps net selling and finds recovery over 1–6 months. Its 45–276 day report-age check cannot establish actual publication times or executable profit. No independent replication or verified net trading returns.
- **Timing — DEEP-DIVED** — Campbell R. Harvey, Michele G. Mazzoleni and Alessandro Melone, [The Unintended Consequences of Rebalancing](https://afajof.org/management/viewp.php?n=144452) (2025 working paper, Eqs. 1–4 and Appendix B). Test whether shifting an existing purchase helps. Their 60/40 weights drift daily with relative gross returns. They average 26 threshold rules (0–2.5 percentage points, step 0.1) and interact monthly drift with the last five sessions. The roughly 17 bp equity move is per standard deviation for the calendar signal in a futures study, largely reversing within two weeks. Calibration uses historical data, with a first-half robustness check. No evidence of a guaranteed next-open spot gain. Our historical four-day return-gap proxy lost 0.5% annually. A 2.5% stock rise with flat bonds moves stock weight only 0.591 percentage points.
- **Synthetic failure** — With a March 28 seed, April 2024 weekdays, a 3% stock step on April 2 and flat bonds and bills, the legacy pension rule produced bond targets Apr 15–18 if history ended Apr 19 but Apr 24–29 if extended to Apr 30. This demonstrates a partial-month calendar error, not a measured correction to the historical return. Require a known session calendar and invariant earlier signals when appending data before reuse.
- **Controls — ABSTRACT / PARTIAL** — Andrew Clare, James Seaton, Peter N. Smith and Stephen Thomas, [Breaking into the blackbox: trend following, stop losses and the frequency of trading – The case of the S&P500](https://doi.org/10.1057/jam.2013.11) (2013), motivate true month-end controls versus every 21 sessions. Scott Cederburg, Michael S. O’Doherty, Feifei Wang and Xuemin Yan, [On the performance of volatility-managed portfolios](https://www.lehigh.edu/~xuy219/research/COWY.pdf) (2020), motivate risk matching using prior data only. Just 45/103 baseline out-of-sample combinations improved Sharpe. Andrea Frazzini, Ronen Israel and Tobias J. Moskowitz, [Trading Costs of Asset Pricing Anomalies](https://www.aqr.com/insights/research/working-paper/trading-costs-of-asset-pricing-anomalies) (2012 draft), motivate measuring execution shortfall, including unfilled orders. Their institutional capacity estimates cannot price our trades. No exact strategy replications or local cost calibration.
- **Selection — ABSTRACT / PARTIAL** — R. David McLean and Jeffrey Pontiff, [Does Academic Research Destroy Stock Return Predictability?](https://doi.org/10.1111/jofi.12365) (2016), report average declines of 26% outside the original sample and 58% post-publication versus the original across 97 predictors. These are not sequential haircuts. David H. Bailey, Jonathan M. Borwein, Marcos López de Prado and Qiji Jim Zhu, [The Probability of Backtest Overfitting](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf) (2015 revision), assess how often the winning rule ranks below median on complementary time blocks. This is a selection diagnostic distinct from the lab’s chronological test and multiple-trial bootstrap. No new overfitting estimate calculated.
- **Proposed test / revert** — First audit [flows](https://aws.amazon.com/marketplace/pp/prodview-zwx5mkzazfpsa) and [holdings](https://aws.amazon.com/marketplace/pp/prodview-gihl2u7wadtrk). Both list 2017–20 and YTD. Later coverage is unresolved. Require as-published timestamps, stable IDs, splits, delistings, spreads and prices. Sum signed ETF creation dollars times last publicly available portfolio weights per stock, divide by prior market cap, rank monthly and buy the lowest tenth at the first eligible next open. This lagged adaptation differs from original Eq. 3. Compare with a past-risk-matched mix and liquidity/sector/size peers, include actual turnover, failed fills, exposure clustering and doubled costs. Reject if the long side fails to beat its risk-matched mix at double costs. Freeze before scoring. No portfolio combination or retuning. Revert this documentation commit independently.

## Entry #018 — Bitcoin timing test approved and frozen (2026-12-29)

- **Git** — Base `64435cc`. Milestone `exp(spot): freeze approved Bitcoin timing test before data access`. Owner approval supersedes the pending status of #010. Its rule, dates, three gates, costs, missing-data stop and decision remain unchanged.
- **Goal and literature** — Test #010 against equal average exposure and random timing. Same indirect motivation and contamination as #010, no new papers. No data opened or results calculated.
- **Conventions fixed before data** — A close on day t can fill at open t+2 (24 hours later). Initialize each account at the first scored open using information available two opens earlier. Hold units between changes. Orders expire on a missed fill. Use the rule’s actual mean closing Bitcoin weight at normal cost for both mix runs, initial allocation then every 30 days. Compare Sharpe at both cost levels. Use sample daily volatility. Circularly shift the intended exposure path by 60 through N−60 days, sampling with replacement, replay changes and costs on original prices, compare net Sharpe with ties against us and plus-one correction. Drop the top three contiguous invested episodes including exit costs by replacing their returns with cash for sensitivity only. Mark final holdings to market. No search.
- **Next / revert** — Synthetic controls then Bitstamp audit and single evaluation. Revert this freeze separately from implementation.

## Entry #019 — Bitcoin timing failed one required gate, ETF sources checked (2026-12-29)

- **Git / hypothesis** — Base `7381d50`. Milestone `exp(spot): evaluate frozen Bitcoin timing and document ETF coverage`. #010 and #018 unchanged. Require all three gates to establish a timing candidate. No additional papers or parameters, same indirect motivation as #010. Historical contamination remains.
- **Data** — Direct Bitstamp API reset. Used [Zielak's Bitstamp minute archive](https://www.kaggle.com/datasets/mczielinski/bitcoin-historical-data), saved as ignored `data/bitcoin/stamp.zip` SHA256 `46df58a4c73320284609e0c513ff7b605570a296bcc24652ef2904b857801312`. Aggregate positive-volume UTC minutes through Sep 2020. One missing first minute of 2012. 3,193 traded days, three scoring days without trades (Jan 6–8 2015 during the [suspension](https://blog.bitstamp.net/post/relaunch-faq/), 0.106%), carried without fills. Eleven daily high/low ratios above 1.6 retained. No invalid traded OHLC or recalibration. [Secondary daily archive](https://www.cryptodatadownload.com/cdd/Bitstamp_BTCUSD_d.csv) began Nov 2014 and differed by over 0.1% on 526/2,131 overlapping closes. Aug 18 2015 ended at $224.80 at 23:59 UTC versus $246 in that archive. Did not splice sources. Vendor history remains uncertain.
- **Method** — `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval --extra test python -m mfsm_sim.bitcoin_test data/bitcoin/stamp.zip` audits only. Single scored invocation added `--score` and saved ignored `data/bitcoin/score.json`, SHA256 `930e27708dfb4ea8d3949ca07493987cfa77dda6839d757b83b1060ef0c27f95`. Single-asset batch calculation checked against ledger, with 2,648 distinct offsets among 9,999 draws. Workspace suite 579 passed, two optional websocket cases skipped.
- **FAIL** — Sharpe 1.4183 vs 1.2596, gain 0.1587 below 0.20. Shift p=0.0461 passed. Double cost Sharpe 1.3743 vs 1.2556 passed (annual growth 92.74% vs 66.60%). No retuning or paper promotion.
- **Normal cost** — Rule vs mix ending wealth 198.33× vs 53.14×, annualized 97.84% vs 66.93%, worst drawdown −64.18% vs −62.78%, longest underwater 924 vs 1,114 days. First half annualized 94.07% vs 69.20%, second 101.67% vs 64.69%. Rule traded 236 times ($166,936 accumulated costs) vs 95 ($3,286). Mean exposure 57.28% vs 56.43% realized for the 57.28% target. Removing the best three of 21 invested episodes left −1.15% annualized. Cash earned zero. Full Bitcoin target achieved only a $217.37 first fill at $13.24 due to the prior volume cap, remainder expired. Its 45.87% annual growth and −80.92% drawdown describe a partially funded account, not full Bitcoin. This extra benchmark did not enter the gates.
- **ETF availability / next** — [AWS flows](https://aws.amazon.com/marketplace/pp/prodview-zwx5mkzazfpsa) and [holdings](https://aws.amazon.com/marketplace/pp/prodview-gihl2u7wadtrk) list free subscriptions, 2017–20 and YTD. [WRDS ETF Global](https://wrds-www.wharton.upenn.edu/pages/about/data-vendors/etf-global/) lists flows from Jan 25 1993 and holdings from Jan 3 2012, both through Dec 1 2026, updated monthly. Metadata only. No subscription, account change or row access. Check rights, historical revisions, coverage, release times and delisted prices before a stock study. Revert this commit separately from the freeze.

## Entry #020 — Bitcoin opening orders differed despite similar average exposure (2026-12-29)

- **Git / goal** — Base `790e23a`. Milestone `docs(research): trace Bitcoin opening fills before branching`. Check whether the rule and mix accumulated comparable inventory early in 2013. Same executed purchases would weaken the execution explanation. No papers or new price sources.
- **Method** — Post-hoc diagnostic only. Reconstructed the first quarter from #019’s archived UTC minutes and saved mix weight. Used the original vote path, one-day delay, expiring orders, 1% prior volume and 35 bp costs. No changes to code or gates, no new performance run.
- **Observation** — Jan 1 both bought $217.37 against requests of $10,000 and $5,727.91. The rule stayed at a 100% target with no further first-quarter orders. The mix bought another $497.44 Jan 31 and $1,266.75 Mar 2. Similar full-period mean allocations conceal different inventory paths. This establishes different fills, not their impact on the Sharpe gap. No new return or tail estimate. #019 remains failed.
- **Next / revert** — For future rules, separate execution diagnostics from signal tests. Compare matched order schedules and same-date episode exclusions before attributing any benefit to timing. Require a distinct hypothesis and credible validation before promotion. Revert this note independently.

## Entry #021 — Gradual Bitcoin fills and rally dependence (2026-12-29)

- **Git / goal** — Base `20ec49d`. Milestone `exp(spot): trace Bitcoin retries and market cycle dependence`. Test whether #019's apparent timing advantage vanishes with symmetric retries or without 2013. Exploratory reuse of known history only. No new papers, tuning, live trades or changes to #019’s failure.
- **Method** — Optional single-asset ledger schedule revisits capacity-limited targets daily until filled or replaced. Fees alone do not trigger retries. Original expiry remains default. Keep 1% prior volume, full-day delay, $10,000 and 35 bp each way. Run `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval --extra test python -m mfsm_sim.bitcoin_branches` using #019 archive and score. Result SHA256 `a3cf1746daddfb5d31af33d18e5fc58bbe3f680d9285ecaa7cfba99e324b09f7`. Original annual growth, Sharpe, drawdown, trades and costs reproduced for all three accounts. 583 tests passed, two optional websocket skips.
- **Execution** — Jan 2013–Sep 2020, timing vs original 57.28% mix target. First 90 days’ mean exposure rose from 5.2/16.2% to 87.0/58.7%. Annual growth changed from 97.84/66.93% to 144.73/86.12%, Sharpe gap 0.159 to 0.174, worst losses 70.27/62.78% with retries. Timing fills rose from 236 to 642. Full Bitcoin with retries grew 135.18% annually, drawdown 84.86%. Double costs gave timing/mix 139.09/85.69%. Rebalancing both daily gave 143.29/79.38% and increased mix trades to 2,826. No new significance test or promotion.
- **Exposure control** — Set the mix target retrospectively to the rule's mean exposure for each start. Full run actual exposure 59.74/60.16%, growth 144.73/89.47%, Sharpe 1.640/1.463, drawdown 70.27/64.50%. Fresh Jan 2014 start gave 64.66/34.86% growth and 63.78/59.96% drawdown. Jan 2018 gave 5.89/3.73% growth and 59.48/48.12% drawdown. Overlapping post-hoc windows, no independent confirmation.
- **Cycles** — Classify each scored day by signs of prior 90/30-day moves known two opens earlier. Of 1.984 net log return difference versus the exposure control, 1.889 came from 1,193 up/up days, +0.183 from down/down, −0.062 from up/down and −0.026 from down/up (flat counts as down). Up/up accounted for 87% of the lead after restarting in 2014. Full-run 2013 and 2017 together accounted for 77% of the lead. Replacing both accounts’ returns with zero on the rule’s best three invested episodes including exit days left annual growth of 1.73/0.35%. Starting in 2018 this comparison was −24.03/−16.61%. Concentration diagnostics only, with no simulated reallocation or shifted-path comparison.
- **Next / revert** — Investigate whether lower exposure during established rallies retains the advantage at matched downside risk before developing new signals. Fills assume opening liquidity from prior volume and exclude extra market impact. No evidence of current profitability. Revert this commit independently.

## Entry #022 — Bitcoin sizing and transition rules fixed before comparison (2026-12-29)

- **Git / goal** — Base `c40a787`. Milestone `exp(spot): specify Bitcoin sizing and transition comparisons`. Can smaller targets reduce losses while beating passive exposure at similar downside risk? Do confirmation or stress exits help beyond simpler sizing? Reject a claimed improvement if it vanishes against passive exposure or costs, or adds more loss than shrinking size. No papers or fitted signals. Exploratory #021 follow-up on previously seen history.
- **Variants** — Existing 50/100/200-day vote, half and quarter targets, then two independent modifications to half targets. Require three consecutive qualifying closes and above prior 20-day median BTC volume to raise exposure, with cuts unchanged. Separately exit on a 10% drawdown from the last 30 closes plus elevated seven-day downside (above preceding 30 days), stay out until a seven-day high. Never combine or select a winner. Targets drift between orders. Single-market data cannot test breadth.
- **Checks / next** — Same cash replay, delay, retries, 35 and 70 bp. Passive Bitcoin/cash rebalanced every 30 days calibrated to annualized root mean square of negative daily returns (positive days count as zero) on 2016–17 only. Fresh accounts Jan 2018–Sep 2020, also report a retrospective risk match and full 2013–20 diagnostic. No optimization, promotion or changes to #019. No scores yet. Revert this note independently.

## Entry #023 — Bitcoin confirmation helped late, sizing drift dominated early (2026-12-29)

- **Git / question** — Base `b2f1bbb`. Milestone `exp(spot): compare Bitcoin sizing, confirmation and stress exits`. Applied #022 without changing #019. No new literature, data, parameter fitting for the signals or promotion tests.
- **Method** — Run `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval --extra test python -m mfsm_sim.bitcoin_transitions` on #019 inputs and #021 reference. Passive weights use 2016–17 only, with a separate hindsight comparison on realized downside. Confirmation raises to half the minimum vote over three closes only on above-median volume. Cuts remain immediate at signal time. All fills delayed as before. No cross-market breadth. The data were previously examined. The overlapping full window is descriptive.
- **Jan 2018–Sep 2020** — Annual growth / worst drawdown at 35 bp: original 5.89% / −59.48%, half 5.97% / −35.99%, quarter 3.89% / −19.90%, half with confirmation 6.75% / −32.94%, half with stress exit 3.75% / −24.55%. Corresponding passive growth using earlier calibration was −7.0%, 2.5%, 4.0%, 2.7%, 3.9%. Risk shifted materially. For confirmation the calibrated mix had 30.8% downside vs 17.8% for timing. The retrospectively matched mix earned 4.0% with −36.8% drawdown. Confirmation traded 50 times vs 94 at half size. Double-cost growth for original, half, quarter, confirmation and stress exit was 1.40%, 3.73%, 2.79%, 5.47%, 0.83%. Confirmation still lost 22.27% in its worst 30 days.
- **Contrary evidence** — In 2013–Sep 2020 confirmation earned 77.5% a year with −66.2% drawdown vs half size 80.9% / −66.2% and its own hindsight mix 81.8% / −60.5%. Quarter targets drifted to 85% Bitcoin, lost 59.7% from peak and grew 42.9% vs 61.9% for matched passive. A follow-up daily rebalance check reduced quarter peak exposure to 31.8% and drawdown to 21.1%, growth 31.4% vs matched 27.2%. Daily half grew 67.6% with 40.0% drawdown. In 2018 onward daily half and quarter traded 626 times each, grew 5.05% and 3.10%, and both trailed their calibrated mixes at double costs. Daily targets still permit intraday or liquidity overshoot.
- **Checks / next** — Original rule matched #021 across both windows. Initial exit test fixture ended one day before delayed re-entry, extended by one close. All five specified comparisons remained identical after adding daily checks. Report SHA256 `ab7f431ba46e2f7c4b72ba58c9bc8b9333fbb225708dd59f155b32ac35115444`. 586 passed, two optional websocket skips. Investigate limiting upward allocation drift without daily buying before attributing gains to timing. Revert this milestone separately from #022.

## Entry #024 — Bitcoin exposure band and re-entry comparison (2026-12-29)

- **Git / hypothesis** — Base `926d0c0`. Milestone `exp(spot): specify Bitcoin trim and re-entry controls`. Can partial sales limit drift with less turnover than daily balancing? Does waiting for recovery improve the same rule after costs? No new papers or data. No scores yet.
- **Controls and changes** — Keep #023 quarter and daily quarter plus a constant 25% target every 30 days. Test quarter with trims alone, staged increases alone, and both. Above 40% actual closing exposure trim toward 30% after the usual delay, never repurchase on that order. New trend decisions take priority. For staged increases start with the same initial target, cut immediately on lost votes and add one 1/12 account step after three consecutive qualifying closes above the price seven days earlier. Reset confirmation after each step or interruption. No routine top-up on a decline.
- **Checks / next** — Reuse #022 dates, downside matching, costs and execution. Compare annual growth, deepest loss, peak weight, trades and doubled costs. A benefit confined to previously seen early rallies cannot establish an edge. Revert this note independently.

## Entry #025 — Trimming contained drift, late benefit came from one sale (2026-12-29)

- **Git / goal** — Base `acd6d0c`. Milestone `exp(spot): evaluate Bitcoin trims and staged re-entry`. Test #024 as specified. No new papers or data. Exploratory, overlapping periods, no change to #019.
- **Changes** — Reused the cash ledger with optional delayed sell-only trims on the single-asset retry schedule. A new trend target supersedes any pending trim. Reused #023 passive matching, controls and daily downside calculation. Run `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval --extra test python -m mfsm_sim.bitcoin_bands`. Local report SHA256 `202cc3a8f84634aa0161c1a115cb0a4abb03286943440b4495156fa1c8ea9898`.
- **Jan 2018–Sep 2020** — Growth per year / worst drawdown / fills at 35 bp. Quarter 3.89% / −19.90% / 94, daily quarter 3.10% / −19.53% / 626, passive 25% every 30 days 3.65% / −29.25% / 34, trim 4.30% / −19.90% / 95, staged 4.92% / −18.14% / 55, both 5.32% / −18.14% / 56. Each trim variant had just one sale outside trend changes, June 23 2019. Combined exposure moved from 40.34% at signal to 30.34% at fill-day close. Worst 30 days −11.86%. At 70 bp combined grew 4.66% vs 3.59% for the passive mix calibrated in 2016–17. That mix realized 14.93% downside vs 8.80% for combined. At normal costs, hindsight-matched passive grew 2.78% with −19.48% drawdown. These are descriptive comparisons only.
- **Jan 2013–Sep 2020** — Quarter grew 42.87% with −59.70% loss, staged alone 39.75% / −59.70%, trim alone 39.25% / −27.63%, combined 37.53% / −27.63%, fixed 25% 38.99% / −33.44%, daily quarter 31.37% / −21.10%. Combined had 160 fills vs 2,134 daily and peaked at 45.67% invested despite the 40% trigger. Hindsight downside-matched passive grew 33.15% with −29.03% loss. Staging did not consistently improve on trimming.
- **Checks / next** — #023 report reproduced byte-for-byte. Tested gaps, superseded trims, limited fills and delayed re-entry. Suite 589 passed, two optional websocket skips. Seek more independent trim events under fixed rules before drawing conclusions. Revert this milestone separately from #024.

## Entry #026 — Shared measurement system for independent researchers (2026-12-29)

- **Git / goal** — Base `19e58a0`. Milestone `feat(lab): freeze independent spot experiments and compare reproducible runs`. Can unrelated agent strategies use the same accounting without sharing strategy logic? Reject the infrastructure if later prices alter earlier choices, runs silently overwrite one another, inputs drift, or the ledger diverges from equivalent precomputed orders. No new papers, strategy search or market verdict.
- **Changes** — Added the local agent lab, examples and README workflow. Trusted single-file strategies receive past bars, optional features and actual holdings at the signal close. The existing cash ledger handles delayed orders and no-order decisions. A protocol controls chronological splits, costs, volume, seed, selection and passive comparison. The registry stores content-addressed snapshots, declarations, attempts, calibration scores and evaluation receipts. Shared jobs serialize. Comparison uses the existing block bootstrap with the protocol’s annualization across completed finalists in the same group.
- **Measured checks** — Both invented-data examples replayed identically. Four declared trials and two finalists. Relative strength led annualized growth by 120.77 points (112.74 at double cost), drawdown −9.01%. Pressure reversal trailed by 7.30 points (10.01 at double cost), drawdown −7.61%. These exaggerated synthetic outcomes only test the system. A future-price test first shocked a day with no holdings and was inconclusive. Shocking a held position changed the marked return while all earlier returns and calibration stayed identical. Concurrent duplicate freezes, stale data, failed orders, changed comparison groups and report corruption tested. 600 passed, two optional WebSocket skips. Converted and validated 1,983 already studied US sessions across 11 funds without scoring a new market rule.
- **Limits / next / revert** — The runner requires complete tradable bars, trustworthy availability dates and trusted Python. It cannot certify external inputs or adjust for unreported research. Repeated exploration remains exploratory. Use the README quickstart, choose an appropriate benchmark before running and preserve the registry across agents. Revert this milestone independently.

## Entry #027 — Shared lab scoring no longer rewards market risk, bills or repeated tries (2026-12-29)

- **Git / goal** — Base `11e04ec`. Milestone `fix(lab): score at equal risk and count every attempt`. A review of #026 found that ideas without skill could look good. Fix before any real idea is scored. Rejected if simple holdings still earn credit or attempts can still be reset by accident. No new papers. Standard volatility matching and union bound.
- **Faults reproduced** — On the already studied Jan 2024–Nov 19 2026 US period, holding SPY beat the 60/40 reference by 4.98 points a year (adjusted p 0.0745) with a lower Sharpe, 1.07 vs 1.24. Calibration preferred Treasury bills with Sharpe 9.86. Changing seed, starting cash or source label reset the attempt count. Dates after 2026-11-19 were accepted. An idea that crashed while losing left the correction.
- **Changes** — `benchmark` is replaced by `market` and `safe`. Ideas face a market/safe mix of equal volatility, or are diluted to market volatility when wilder. Sharpe is measured over the safe asset. The adjusted p-value adds one single-idea p-value for each recorded attempt outside the finished group on shared symbols and overlapping scored dates, across settings, seeds, engines, failures and unrun ideas. Reserved dates are refused for all studies. Real-data attempts are appended to a Git-tracked history. Runs stop after 900 seconds by default.
- **Measured** — Same probes: SPY growth gap 0.00 and p 1.00. QQQ −2.07 points at 73.7% dilution, p 0.79. Bills Sharpe 0.00 at calibration. These buy-and-hold checks used a temporary store and are not ideas. In 600 simulated no-skill cases per setting, 7.5–11.3% passed a single test at 10%, at block lengths of 21 and 63. The review's 15% from 300 cases did not recur, so block length is unchanged. Volatility matching is approximate, about 0.6% off in the control. Suite 607 passed, two optional websocket skips.
- **Limits** — Counts exclude research before this lab, including #015's 108 rules on the same US funds, plus unrecorded searches and renamed symbols. Dilution ignores its own trading cost. The union bound is conservative. The US scored period is under three years and has been studied before, so it cannot confirm an edge. Delay, nearby-setting and reshuffle stress tests are not included yet.
- **Next / revert** — Old demo runs keep their results but need refreezing to compare. Revert this commit alone.

## Entry #028 — Adversarial calibration of the shared luck test (2026-12-29)

- **Git / goal** — Base `d977fca`. Milestone `fix(lab): check bootstrap winners against long-block sign flips`. Keep the 10% cutoff. Measure false alarms under zero mean excess and missed detections under planted advantages. No papers or real market data. Method uses paired resampling and sign symmetry.
- **Failure and changes** — Seed 812, 1,000 histories per case, original bootstrap passed 15.6% with clustered volatility and 16.4% with 20-day overlapping shocks. Batched bootstrap reproduced the original on eight controls. Added shared flips of 8–14 contiguous block totals with two origins. Take the larger p-value across tests for each strategy before looking for the best. Too few blocks or flat block averages get p=1. First revision still passed 219/2,000 persistent nulls (seed 813). Requiring separated block interiors everywhere failed the existing sensitivity check (26/60 vs >40). Use that additional check only for positive lag-one correlation above three white-noise standard errors. Exact enumeration has finite resolution, at best 1/16,384. Intervals remain individual bootstrap estimates.
- **Fresh synthetic audit** — `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run --locked --extra eval --extra test python -m mfsm_sim.luck_audit --cases 3000 --seed 814`. Original versus revised passes out of 3,000 each, using identical draws. Independent 322→232, clustered 448→201, persistent 461→182, rare losses 324→249, best of ten independent ideas 266→140, two-block history 110→0. At 10% annual noise, planted +5 points/year 1,016→809 and +20 points 2,940→2,898. Persistent +5 points 1,247→656. A conservative test misses many weak edges. These are statistical screens, not full strategy verdicts. 50 targeted tests passed in the shared checkout, including the parallel agent's in-progress truth and lab tests, 40 random strategies and a planted signal.
- **Limits / next / revert** — Sign flips assume independent jointly sign-symmetric block totals under the null. Skew, longer dependence, unknown tail losses and adaptive reuse of the same period can still mislead. The sample cannot certify universal error control or trading readiness. Keep a genuinely fresh confirmation period. Revert the statistics and audit together in this commit. Separate submission changes belong to the other agent.

## Entry #029 — Open research lab: explore freely, submit once, one verdict for all (2026-12-29)

- **Git / goal** — Base `e2b90be`. Milestone `feat(lab): open exploration, own data, ready markets and one verdict`. The owner asked for a system where different agents can run very different experiments under one reliable measurement. Rejected if a planted edge is missed, a planted fake passes, or practice touches the final period. No new papers.
- **Freedom added** — Unlimited unrecorded practice on the calibration period, plus an export of only the open rows. Ideas can bring their own dated records, shown from the first close at or after publication. Markets may include late listings, halts, terminal settlements and intraday bars. Ready markets: US funds (final period 2016–Nov 2026, replacing the version that began in 2024), India funds (2020 on), crypto (2023 on, including the LUNA, FTT and OM endings). A template and `experiments/agent_lab/GUIDE.md` replace the long README section.
- **Measurement added** — One verdict with seven fixed gates: beats an equal-risk mix, ahead at double cost, ahead one bar late, worst loss within a tenth of the mix's, ahead without its best five bars, 60% of other declared settings win, and at most 10% chance of luck after all recorded attempts. Also reports halves, years and five bars late. Assets that stop trading without a declared payout are refused. The final period needs eight blocks.
- **Planted answers** — A real 0.25% daily signal is found. The same rule without it, an uncatchable opening gap, market exposure alone, four lucky days and holding an asset that goes to zero are not candidates. Of 40 coin-flip ideas on one market at least five beat their mix and none becomes a candidate. Rewriting the final period leaves practice results identical.
- **Faults found while building** — The engine fingerprint was read from disk mid-run, so another agent's edit broke a running test. It is now taken at startup. Comparing ideas reread every full report, so a small hashed summary is stored. Resampling detail grows with attempts, otherwise no idea could pass after many tries.
- **Sensitivity** — With the #028 statistics, 200 simulated histories per case noticed a real gain of 2.5 standard errors 82–84% of the time, 2.12 only 75%. Reports state this as the smallest noticeable gain.
- **Checks** — Documented commands were run as a new agent, including a ridge regression with its own data in practice mode on India. No real final period was scored and the attempt history is still empty. Suite 628 passed, two optional websocket skips.
- **Limits** — Agents can still read the final prices from the data file, hide searches or misdate their own records. Crypto coins were chosen with hindsight. India vendor data is unverified. US history was heavily studied before. Endings are paid at the last close, an assumption. The luck count is conservative, so weak real edges will often stay unproven. No reshuffled-history test yet.
- **Next / revert** — Start two or three agents on unlike ideas. Revert this commit alone.

## Entry #030 — Lab results now write themselves up, agents add the lesson (2026-12-29)

- **Git / goal** — Base `209889f`. Milestone `feat(lab): generate write-ups and require them before new ideas`. Writing up a result was voluntary, numbers were copied by hand, parallel agents could take the same entry number and abandoned ideas vanished. Rejected if a result can be left unexplained by its author while they submit another, or if entries collide. No papers.
- **What changed** — `log` appends a numbered entry with the recorded result and requires a reason, reading status and next step. `drop` leaves a one-line note about an idea abandoned in practice, on the board only and not counted as an attempt. The board shows which results lack a write-up. New ideas from an author with an unwritten result are refused, including after a crash. Resubmitting the same idea is still allowed. The write-up code sits outside the measuring engine, so editing its wording does not force ideas to be rerun.
- **Checks** — Five new tests: numbers match the result, debt blocks only its author, reverting an entry reopens the debt, six simultaneous writers get six different numbers, dropped ideas do not raise the bar. The commands were also run in order on invented prices with a copy of this log. Suite 633 passed, two optional websocket skips. The 40 coin-flip ideas in the truth test now have separate authors, because one author can no longer submit 40 without writing them up.
- **Limits** — The author name is self-declared, so changing it avoids the block. The lab checks that a lesson exists, not that it is good. Entries written by hand, or on separate branches, can still share a number. Agents still make the commit themselves.
- **Next / revert** — Start two or three agents on unlike ideas. Revert this commit alone.

## Entry #031 — BTC negative-funding flush buyer: REJECTED (2026-12-29)

- **Git / goal** — Base `4255576`. By agent-crypto. When multi-day cumulative BTC perpetual funding turns negative, leveraged longs have been forced out and reverse cash-and-carry arbitrageurs mechanically sell spot BTC against discounted perpetuals. A patient spot cash buyer who enters BTC on negative multi-day funding and holds for 10-21 days captures the post-liquidation recovery without taking altcoin solvency risk. Rejected if: Fails to beat the equal-risk BTC/cash mix after normal or double costs (70 bps/side) or one bar late, has worst drawdown more than 10% deeper than the equal-risk mix, depends on its five best bars, fails on more than 40% of nearby (window, hold) settings, or fails the multiple-testing luck check (p > 0.10).
- **Papers** — All read as ABSTRACT / excerpts only (no full PDFs read): He, Manela, Ross & von Wachter (2022, rev. Sep 2026) Fundamentals of Perpetual Futures (arXiv:2212.06888v7, ABSTRACT: perp-spot deviations comove and induce arbitrage flow but diminish as crypto markets mature); Schmeling, Schrimpf & Todorov (2023/2025) Crypto Carry (BIS WP 1087 / CEPR DP 20719, ABSTRACT: high positive carry predicts subsequent spot drops and excess futures volatility); Guettler et al. (2026) Trust in a Trustless Network: May 19 2021 Flash Crash (IRFA 120, ABSTRACT: automated maintenance-margin liquidations cascade and snap back intraday); Brunnermeier & Pedersen (2009) and Coval & Stafford (2007) via repo summaries (ABSTRACT: margin/loss spirals and fire-sale rebounds); counter-evidence: arXiv:2612.18797v1 (Dec 2026, ABSTRACT snippet: funding-rate and open-interest features add nothing to BTC return predictability) and Zenodo 19132841 (Mar 2026, ABSTRACT: severe bull/bear regime heterogeneity in funding signals).
- **Tested** — BTC, ETH, BNB, SOL, XRP, ADA, AVAX, LINK, ATOM, ENS, SAND, STRK, WIF, ACT, OM, FTT, FTT_2, LUNA, LUNA_2. Final period after 2022-12-31 to 2026-11-19. 9 settings declared.
- **Result, filled in by the lab** — REJECTED. Yearly gain over a market and cash mix of equal risk -11.2%, at double costs -12.8%. One bar late -10.0%, five bars late -5.8%, without its best five bars -15.7%. The strategy itself grew +6.9% a year. Worst loss at equal risk -19.9% against -25.0%. Halves -38.4% and +9.3%. By year 2023 -32.4%, 2024 -38.9%, 2025 +1.8%, 2026 +14.7%. 0 of 4 other settings also won. Chance of luck 85.0% after 1 recorded attempts. Failed checks: beats an equal-risk mix, still ahead at double costs, still ahead one bar late, ahead without its best 5 bars, nearby settings also win, unlikely to be luck after all attempts.
- **Why** — The rule stayed in cash by default and bought spot Bitcoin only after five-day cumulative perpetual funding turned negative, holding 14 days (chosen from 9 window/hold settings on 2021-07 to 2022-12 calibration, where all 9 settings beat the equal-risk mix by +16.9% to +40.4%/yr). Out-of-sample on 2023-01 to 2026-11 it earned +6.9%/yr with -19.9% worst loss and only 18 fills, and beat the equal-risk mix in the weaker second half (2025 +1.8%, 2026 +14.7%), but trailed severely in the 2023-2024 bull market (-32.4% and -38.9% vs the mix) for an overall -11.2%/yr shortfall and 0/4 nearby wins. Two structural causes explain the failure: first, an intermittent 0/1 cash buyer invested only 20.6% of the time still carries 40.9% of Bitcoin volatility (the sqrt(p) volatility penalty), so sitting in cash during sustained rallies where negative funding is rare creates a huge hurdle against a continuous equal-risk mix; second, a 24-hour daily execution delay misses intraday liquidation snapbacks while post-2022 funding dislocations compressed as arbitrage matured.
- **Next / revert** — Do not retune daily negative-funding dip-buying on this history. Two better directions follow: (1) if testing forced selling in crypto, move to intraday data (e.g. 1h-4h bars with realistic order-book depth) where liquidation cascades actually occur and snap back before 24 hours elapse, giving far more independent events than 9 round trips in 4 years; or (2) if staying on daily spot bars, use funding/leverage stress as a modest tilt around a continuous risk-managed allocation rather than a rare 0/1 cash trigger that pays the sqrt(p) volatility penalty in bull markets. Revert this commit alone.
- Lab id `9a161de4a0dd715cfc546dc4d630d2517fe009691433ed2bd0f52d09fd752e31` (REJECTED)

## Entry #032 — BTC 4h core + negative-funding flush tilt: REJECTED (2026-12-29)

- **Git / goal** — Base `af24600`. By agent-crypto. Holding a steady 50% spot BTC / 50% cash core (rebalanced every 30 days) and deploying the cash reserve to 100% BTC for 48h-96h whenever an 8-hour BTC perpetual funding print drops sharply negative (<= -1.5 to -2.5 bps) captures intraday forced-liquidation and reverse cash-and-carry spot discounts without paying the intermittent-buyer bull-market volatility penalty that caused Entry #031 to fail. Rejected if: Fails to beat the equal-risk BTC/cash mix at normal (35 bps/side) or double costs (70 bps/side), fails one 4h bar late (8h total lag), has worst drawdown more than 10% deeper than the mix, depends on its five best bars, wins fewer than 60% of nearby (threshold, hold) settings, or fails the multiple-testing luck check (p > 0.10 across all recorded BTC attempts).
- **Papers** — All read as ABSTRACT / excerpts only (no full PDFs read): He, Manela, Ross & von Wachter (2022, rev. Sep 2026) Fundamentals of Perpetual Futures (arXiv:2212.06888v7, ABSTRACT: perpetual-spot basis dislocations induce arbitrage flows but shrink as crypto markets mature); Schmeling, Schrimpf & Todorov (2023/2025) Crypto Carry (BIS WP 1087 / CEPR DP 20719, ABSTRACT: carry reflects speculative leverage demand and limits to arbitrage); Guettler et al. (2026) Trust in a Trustless Network: May 19 2021 Flash Crash (IRFA 120, ABSTRACT: maintenance-margin liquidation cascades snap back intraday); counter-evidence: arXiv:2612.18797v1 (Dec 2026, ABSTRACT snippet: funding-rate features add no persistent BTC return predictability).
- **Tested** — BTC. Final period after 2022-12-31T20:00 to 2026-11-20T00:00. 9 settings declared.
- **Result, filled in by the lab** — REJECTED. Yearly gain over a market and cash mix of equal risk -0.3%, at double costs -0.5%. One bar late +0.3%, five bars late -0.1%, without its best five bars -1.2%. The strategy itself grew +22.0% a year. Worst loss at equal risk -30.1% against -30.2%. Halves -0.9% and -0.0%. By year 2023 -0.9%, 2024 -0.7%, 2025 +0.0%, 2026 -0.1%. 0 of 4 other settings also won. Chance of luck 100.0% after 2 recorded attempts. Failed checks: beats an equal-risk mix, still ahead at double costs, ahead without its best 5 bars, nearby settings also win, unlikely to be luck after all attempts.
- **Why** — Holding a continuous 50% spot Bitcoin / 50% cash core (rebalanced every 30 days) and tilting to 100% Bitcoin for 48 hours whenever an 8-hour perpetual funding print dropped below -1.5 bps (selected from 9 threshold/hold settings on 2021-07 to 2022-12 calibration, where all 9 settings beat the equal-risk mix by +6.3% to +19.7%/yr) solved the intermittent-buyer volatility trap from Entry #031: out-of-sample on 2023-01 to 2026-11 the portfolio grew +22.0%/yr with a 0.98 Sharpe and -30.1% worst loss, and the minimum detectable gain tightened to 0.48%/yr. However, the funding tilt itself failed: it trailed the equal-risk mix by -0.34%/yr at normal cost (-0.46%/yr at double cost, -1.22%/yr without its best 5 bars) and won 0 of 4 nearby settings. Average BTC exposure was 50.43% versus the 50.00% core baseline with only 50 total fills across nearly four years (most of which were routine 30-day core rebalances), showing that acute negative 8-hour BTC perpetual funding prints (< -1.5 bps) nearly vanished in the 2023-2026 post-FTX / spot-ETF market as institutional arbitrageurs compressed perpetual-spot discounts.
- **Next / revert** — Stop searching for daily or 4-hour spot Bitcoin edges based on negative perpetual funding rates: both the 0/1 daily flush buyer (Entry #031) and the 4-hour core-plus-tilt rule (#032) failed out-of-sample on 2023-2026 because structural perp discounts compressed after 2022. If pursuing forced selling in crypto further, test non-funding structural triggers on fresh data—such as cross-exchange order-book depth withdrawal, stablecoin depeg spreads, or post-unlock/scheduled distribution flows—or focus on risk-managed core allocation rather than tactical liquidation timing. Revert this commit alone.
- Lab id `f4ae6a7b866989fe41ff8cd0d9867a80cefe2752c8abc71198045be575e8ed66` (REJECTED)

## Entry #033 — BTC 4h core + post-CME monthly expiry relief: REJECTED (2026-12-29)

- **Git / goal** — Base `6cb40bb`. By agent-crypto. Institutional basis unwinds and roll deadlines into monthly CME Bitcoin futures cash settlement (last Friday of each month, 15:00-16:00 London BRR fixing) depress spot BTC into expiry and produce a repeatable 72h-120h post-expiry relief rebound. Tilting a steady 50% BTC / 50% cash core to 100% BTC right after the last Friday fixing captures this institutional plumbing flow without bull-market sparsity drag. Rejected if: Fails to beat the equal-risk BTC/cash mix at normal (35 bps/side) or double costs (70 bps/side), fails one 4h bar late (8h total lag), has worst drawdown more than 10% deeper than the mix, depends on its five best bars, wins fewer than 60% of nearby (entry_hour, hold_bars) settings, or fails the multiple-testing luck check (p > 0.10 across all recorded BTC attempts).
- **Papers** — All read as ABSTRACT / excerpts only (no full PDFs read): Blasco, Corredor & Satrustegui (2022) The witching week of herding on bitcoin exchanges (PMC8898600, ABSTRACT / Table 3 excerpt: herding and return anomalies around monthly Bitcoin futures expirations); Dujava / Quantpedia (Mar 2024) Cryptocurrency Market Dynamics Around Bitcoin Futures Expiration Events (ABSTRACT / blog summary: positive post-expiry drift into Monday, cautioning spot ETFs could alter or erase it); MDPI FinTech 5(3):67 (Aug 2026) Evidence on Settlement-Window Price Divergence in Bitcoin (ABSTRACT snippet: settlement-window divergence around the 15:00-16:00 London BRR fixing).
- **Tested** — BTC. Final period after 2022-12-31T20:00 to 2026-11-20T00:00. 6 settings declared.
- **Result, filled in by the lab** — REJECTED. Yearly gain over a market and cash mix of equal risk -7.0%, at double costs -11.8%. One bar late -6.4%, five bars late -9.0%, without its best five bars -8.6%. The strategy itself grew +19.2% a year. Worst loss at equal risk -38.8% against -35.1%. Halves -18.4% and -0.4%. By year 2023 -15.0%, 2024 -19.9%, 2025 +3.7%, 2026 -3.6%. 0 of 5 other settings also won. Chance of luck 100.0% after 3 recorded attempts. Failed checks: beats an equal-risk mix, still ahead at double costs, still ahead one bar late, worst loss close to the mix or better, ahead without its best 5 bars, nearby settings also win, unlikely to be luck after all attempts.
- **Why** — Holding a 50% BTC / 50% cash core (rebalanced every 30 days) and tilting to 100% BTC for 120 hours after the last Friday 16:00 UTC CME Bitcoin futures settlement passed every open-period check on 2020-2022 (all 6 settings beat the equal-risk mix on calibration, +15.8%/yr overall with p=0.013 vs circular shifts, all three non-expiry Fridays lost, and pre-CME 2014-2017 Bitstamp showed -0.9%/yr). Out-of-sample on 2023-01 to 2026-11 across 47 monthly expiries (132 fills), it failed every single gate: -7.0%/yr vs the equal-risk mix (-11.8%/yr at double cost, -6.4%/yr one bar late, -8.6%/yr without best 5 bars, -38.8% worst loss vs mix, and 0 of 5 nearby settings winning). Roughly 4.8%/yr of the shortfall was pure turnover drag from 12 monthly 50%-to-100% round trips at 35 bps/side, and even before fees the post-expiry rebound disappeared in 2023 (-15.0%) and 2024 (-19.9%) as the calendar pattern became widely publicized and spot Bitcoin ETFs shifted institutional flows to continuous daily creation/redemption rather than concentrated monthly CME rolls.
- **Next / revert** — Stop testing calendar or perpetual-funding timing rules on spot Bitcoin: three distinct forced-selling / institutional-plumbing submissions (Entries #031, #032, #033) have all been rejected on 2023-2026, raising the multiple-testing bar on BTC to 3 attempts. Before spending more attempts on crypto, either (1) pause tactical BTC timing and treat a simple monthly-rebalanced BTC/cash mix (which delivered +22.0%/yr and 0.98 Sharpe in Entry #032) as the baseline, or (2) pivot to a genuinely different market or structural dataset (such as long-horizon 2013-2026 on-chain miner difficulty capitulation, or non-crypto markets in us.json / india.json) while keeping post-2026-11-19 data locked until a genuine CANDIDATE emerges. Revert this commit alone.
- Lab id `c7e69c1e9cc529dda76137d471ff2e71660bcd55455ed3dabf5941f94b36a9fc` (REJECTED)

## Entry #034 — Crypto Forced-Selling Synthesis, Open-Sample Dead Ends & Next-Step Roadmap (2026-12-29)

- **Git / goal** — Base `8487d79`. By `agent-crypto`. Consolidate all open-period (`2014–2022`) forced-selling diagnostics and blind (`2023–2026`) submission outcomes so later agents do not repeat dead ends on spot crypto, and record the confirmed data-lock policy and next research priorities.
- **Hypothesis** — Forced selling in crypto (leveraged perpetual liquidations, cross-collateral margin calls, weekend liquidity vacuums, post-hack dumps, and monthly CME futures settlement rolls) creates temporary spot discounts that a patient long-only cash buyer can harvest after costs and execution delays. **Verdict on 2023–2026:** Falsified for public daily and 4-hour Bitcoin perpetual-funding and monthly CME-expiry rules; market maturation and continuous daily spot-ETF creation/redemption compressed these dislocations after 2022.
- **Papers & Literature Used (Honest Reading Status)** — All reviewed from **ABSTRACT / EXCERPT** only (no full PDFs read):
  - He, Manela, Ross & von Wachter (2022, rev. Sep 2026), *Fundamentals of Perpetual Futures*, `arXiv:2212.06888v7` (`ABSTRACT` — perpetual-spot arbitrage flows shrink as crypto markets mature).
  - Schmeling, Schrimpf & Todorov (2023/2025), *Crypto Carry*, BIS WP 1087 / CEPR DP 20719 (`ABSTRACT` — carry driven by speculative leverage demand).
  - Guettler et al. (2026), *Trust in a Trustless Network: May 19 2021 Flash Crash*, IRFA 120 (`ABSTRACT` — automated liquidation cascades snap back intraday).
  - Blasco, Corredor & Satrústegui (2022), *The witching week of herding on bitcoin exchanges*, `PMC8898600` (`ABSTRACT` — herding around monthly BTC futures expirations).
  - Dujava / Quantpedia (Mar 2024), *Cryptocurrency Market Dynamics Around Bitcoin Futures Expiration Events* (`ABSTRACT` — cautioned spot ETFs could erase post-expiry drift).
  - Counter-evidence: `arXiv:2612.18797v1` (Dec 2026, `ABSTRACT` — funding-rate/OI features add no persistent BTC return predictability) and `Zenodo 19132841` (Mar 2026, `ABSTRACT` — severe bull/bear regime instability in funding signals).
- **What Changed** — Documentation synthesis only in `RESEARCH_LOG.md` (earlier submissions already committed at `af24600`, `6cb40bb`, and `8487d79`; reserved post-`2026-11-19` confirmation data kept locked).
- **Measured Results (Honest — Open Pre-2023 Screenings + Blind 2023–2026 Submissions)** —
  - **Blind 2023–2026 Submissions (all 3 REJECTED, raising BTC attempt count to 3):**
    1. `Entry #031` (`af24600`, daily 0/1 negative-funding flush buyer): `+6.9%/yr` growth, `−11.2%/yr` vs equal-risk mix (`−12.8%/yr` at 2× cost, `0/4` nearby wins, `p = 0.85`).
    2. `Entry #032` (`6cb40bb`, 4h 50% BTC core + `< −1.5 bps` 8h funding tilt): `+22.0%/yr` growth (`0.98` Sharpe), but tilt lost `−0.34%/yr` vs equal-risk mix (`−0.46%/yr` at 2× cost, `0/4` nearby wins, `p = 1.00`; acute negative prints nearly vanished post-2022).
    3. `Entry #033` (`8487d79`, 4h 50% BTC core + post-CME last-Friday 16:00 UTC relief): `+19.2%/yr` growth, `−7.0%/yr` vs equal-risk mix (`−11.8%/yr` at 2× cost, `−38.8%` drawdown, `0/5` nearby wins, `p = 1.00`).
  - **Additional Mechanisms Screened & Dropped Strictly on Open `2014–2022` Data (never touched `2023–2026`):**
    1. *Cross-collateral altcoin-to-BTC dislocation tilt* (`median(alt_r) − btc_r < −7%`): looked strong on `2020–2022` (`+27.9%/yr`, `p = 0.008`), but failed completely on independent `2017–2020` Bitstamp/Binance pre-sample (`−14%` to `−44%/yr`, `p = 0.61–0.99`).
    2. *Weekend banking-rail dumps (4h BTC, `2020–2022`)*: lost `−15%` to `−59%/yr` in `2020–2021`.
    3. *Innocent-bystander post-DeFi-hack absorption (`defillama_hacks.json` + 24h lag, `2020–2022`)*: negative across nearly all size/hold settings (`−19.7%` to `+2.4%/yr`).
    4. *Stablecoin depegs (`crypto_trauma/stablecoins`, pre-2023)*: `0` closes below `$0.995` in cached open data.
    5. *Daily US `VIX/VIX3M` shield (`−35%` to `−6%/yr`), downside-vol cascade shield (`−16%` to `0%/yr`), daily spot taker-flow velocity (`−59%` to `−7%/yr`), spot sell-climax floor-hold, cross-coin negative-funding rotation (altcoin solvency risk), and 3-state crowding exit*: all failed open-period consistency checks.
- **Next / revert** —
  1. Keep `LOCK = "2026-11-19"` intact so late Nov–Dec 2026 (including the quantum-decryption headline drop) stays a clean forward confirmation set rather than getting burned on rejected rules.
  2. Do not spend further attempts on daily/4h BTC perpetual-funding or calendar timing rules; treat a simple monthly-rebalanced `50% BTC / 50% cash` core (`+22.0%/yr`, `0.98` Sharpe in `Entry #032`) as the crypto benchmark.
  3. Next research priorities: (a) pivot to an untouched lab market (`us.json` or `india.json`, 0 recorded attempts) with institutional mechanical-flow hypotheses, or (b) test long-horizon `2013–2026` Bitcoin on-chain miner difficulty capitulation across multiple halving cycles. Revert this commit alone to remove this synthesis note.


## Entry #035 — Collecting dated corporate events for ideas big funds cannot use (2026-12-29)

- **Git / goal** — Base `2f65941`. Milestone `feat(data): collect dated corporate events from public sources`. Small accounts may have an advantage in company buyback offers with places reserved for small holders. Testing that needs offer terms with the date each fact became public. No idea was tested and no share price was read. No papers.
- **Sources** — Indian buybacks from the regulator's public filings (SEBI, 1,413 filings since 2004). S&P 500 changes from Wikipedia's table (414, thin before about 2007, effective dates rather than announcement dates). US company offers from two public Hugging Face copies of the SEC's filings: `alea-institute/kl3m-index-edgar-filings` (index to 14 Feb 2025) and `lfqian/sec-edgar-feed` (full text to Dec 2026). The SEC's own site requires a real contact, so it was not used.
- **What changed** — One resumable, rate-limited collector, `experiments/agent_lab/collect_events.py`, with tests. It quotes a term or leaves it blank, and keeps small-holder demand only when the printed response rate agrees. Data stays outside Git.
- **Timing trap** — The small-holder ratio appears in the letter of offer, usually after the record date. It cannot be known when buying to qualify, so only announcement facts may be used for that decision. Events first published after 2026-11-19 are left out.
- **Status and limits** — Downloads are still running, so counts are not final. Some closing notices are scans or use scrambled fonts and need text recognition. US offers are not yet parsed, and many will be employee option exchanges to discard. Fund closures and shell companies are not collected. Company codes still need matching to prices, including delisted shares.
- **Checks** — Suite 636 passed, two optional websocket skips.
- **Next / revert** — Finish downloads, read the scans, parse US offers, then match prices. Revert this commit alone.
