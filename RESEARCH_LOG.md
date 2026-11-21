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
