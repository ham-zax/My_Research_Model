# Market Feedback-State Model (MFSM)

MFSM is a Python market simulator and research project. Run it to generate synthetic selloffs, predict the payoff of buying or selling, and compare strategies on the same simulated events. The simulator generates its own data and runs locally without market data or API keys.

The research asks why two selloffs that look similar on a price chart can have different outcomes. The simulated market includes news that changes value, temporary liquidity shocks, and forced selling that can amplify a decline. The repository also contains the broader canonical framework for reasoning about funding stress, collateral feedback, and how the market's internal state changes its response to shocks.

## Shared experiment lab

Use this entry point when several agents want to compare spot trading ideas. Each author owns
a single Python file. Authors can develop independently against the same protocol and store.
Use trusted code only. The runner executes the frozen Python with your local permissions.

### Try two agents on invented data

```bash
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
run_research_lab() { uv run --locked --extra eval --extra test python -m mfsm_sim.agent_lab "$@"; }
demo=experiments/agent_lab
uv run --locked --extra eval --extra test python "$demo/demo.py"
first=$(run_research_lab freeze "$demo/protocol.json" "$demo/rotation.py")
second=$(run_research_lab freeze "$demo/protocol.json" "$demo/pressure.py")
run_research_lab run "$first"
run_research_lab run "$second"
run_research_lab verify "$first"
run_research_lab list
run_research_lab compare "$second"
```

### Submit a new idea

1. Copy [rotation.py](experiments/agent_lab/rotation.py) or [pressure.py](experiments/agent_lab/pressure.py)
   under a unique name. Set a literal `SPEC` with author, name, hypothesis, rejection condition and
   **all** trial parameter dictionaries. Use `[{}]` for one rule. Rejection text is for human review.
2. Implement `fit(history, params, seed)`. It receives only the fit period and returns
   `decide(days, account)`. Use local seeded random generators. Decisions may use learned models,
   arbitrary features, past events, counters, multiple assets, actual account weights or cash.
   Each day has `.date`, `.bars[symbol]` with open/high/low/close/volume, and `.features`.
   Each call receives history through the decision close, plus `account.units` and `account.cash`
   at that close. Return target fractions such as `{"A": 0.3, "B": 0.1}`. Omitted assets target
   zero. Return `{}` to sell everything or `None` to leave units alone. Unfilled orders expire.
3. Freeze and run as above. Use the same protocol for competing ideas. A change to the protocol,
   data, or measured engine creates a different comparison group. Keep strategy code self-contained.
   Never read the full dataset, future labels, private results or external state from the idea.
   The interface limits accidental lookahead. It cannot sandbox Python or detect hidden searches.
4. Inspect the report, verify the run and log the outcome including failures per AGENTS.md.
   The chosen trial maximizes the declared calibration metric (first wins ties). Sharpe is always
   measured above the protocol's `safe` asset, so holding bills earns no credit. Selection is
   locked before evaluation. Each scenario refits on the original fit rows with fresh state.
   Initialize indicators from the supplied history. The first decision is at the prior split's
   final close. Scoring starts on the next row with fresh cash. Delay 1 fills at the next open,
   delay 2 one open later. A daily UTC crypto close borders the next open, so use 2 for a full day.
   Every account pays its own costs and faces the same prior-volume limit. Double costs multiply
   fees and spread without reselection. Remaining holdings are marked at the final close.

### Data and comparisons

- The [demo protocol](experiments/agent_lab/protocol.json) defines the shared economics and split
  endpoints (inclusive). Use a separate protocol for other markets, time windows, benchmarks or
  research questions. Selection supports `sharpe`, `total_return` or `max_drawdown` (least loss).
  Residual cash earns zero. `market` holds the reference weights (sum 1) and `safe` names the bill
  fund, or `null` for cash at zero.
- Every idea is judged at equal risk. The benchmark is a mix of `market` and `safe` with the same
  volatility as the idea, rebalanced every `rebalance` sessions under the same costs and limits.
  Leverage is forbidden, so an idea wilder than the market is instead diluted with the safe asset
  down to market volatility (`strategy_share`, before dilution costs). `scored_returns` and
  `excess_growth` use that diluted series. `strategy.metrics` keeps the undiluted account. Shares
  use the full scored period, so this is a yardstick and not a tradable rival.
- Prices after 2026-11-19 are refused for every study. They are reserved for final confirmation.
  Changing `LOCK` in `strategy_lab.py` needs the owner's explicit approval.
- For previously studied US funds, run
  `uv run --locked --extra eval --extra test python experiments/agent_lab/us_funds.py`
  with the existing local Yahoo cache and use [us_funds.json](experiments/agent_lab/us_funds.json).
  This converts adjusted fund units, preserves dollar volume and includes VIX and VIX3M as
  `vix` and `vix3m`. Treat this history as exploratory. SPY is the market and BIL the safe asset.
- Other adapters supply a JSON array of ordered rows. The data path is relative to the protocol.
  Example row for one symbol:
  `{"date":"2024-01-02","bars":{"A":[10,12,9,11,500]},"features":{"pressure":0.4}}`.
  Use one currency, consistent tradable units and features released by that close. Include a
  positive-volume bar for every symbol on every row. A 365-day calendar must be continuous.
  Verify exchange calendars, vintage timestamps, listing history, corporate actions and settlements
  upstream. Never remove halted or delisted assets to satisfy the input check. Studies needing
  missing quotes or delisting payouts should use the underlying spot ledger directly until an
  appropriate adapter exists.
- The default ignored store is `data/agent_lab`. Pass `--store PATH` before the command to use
  one shared local folder across checkouts. Registration snapshots source, protocol, inputs and
  engine fingerprints. The store keeps attempt receipts and failure messages. Heavy jobs queue
  on a filesystem lock. Identical submissions reuse their ID. `run` returns a saved result if present.
  `verify` executes again and requires identical results. Keep the same engine and environment.
  A run stops after 900 seconds and counts as failed. Pass `--limit SECONDS` before the command
  to change this.
  Only the single strategy file is snapshotted, so imported helpers need separate version control.
- [history.jsonl](experiments/agent_lab/history.jsonl) appears with the first real-data idea. It
  records each declaration, finish and failure. **Commit it with your log entry and never edit or
  remove lines.** It survives a deleted or different store. Invented-data runs are not recorded.
- Inspect `<store>/<id>/report.json` for calibration results, selected index, normal and stressed
  scores, target orders, requested and filled units, fees, cash, equity and daily returns.
  `compare ID` lists every registered idea in that group. Growth gaps are differences in CAGR.
  Use `adjusted_p` to judge luck. Finished ideas in the group are corrected jointly by a paired
  block bootstrap of mean daily excess. Every other recorded attempt that shares a symbol and
  overlaps the scored dates adds one more `single_p`. This includes other settings, seeds and engine
  versions, and unrun or failed ideas. Rerunning the same idea after an engine edit counts once.
  It cannot see unrecorded searches, renamed symbols or studies made before this lab. The interval
  is individual. Synthetic performance is a software check.
  No command grants permission to trade or declares an edge.

## Run the simulator

From the repository root, use `uv` to install the locked Python environment. These examples use Python 3.14 and a Bash shell.

```bash
uv sync --locked --python 3.14 --extra eval --extra test
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1

# Compare flat, buy-the-dip, sell-the-dip, order-flow, and oracle strategies.
uv run --locked --extra eval python scripts/run_mfsm_sim_edge.py \
  --start 0 --count 12 --risk-control --output data/demo-baselines/result.json

# Inspect buy/sell predictions and scenario probabilities for three episodes.
uv run --locked --extra eval python scripts/benchmark_mfsm_sim_filter.py \
  --seed-start 1 --seeds 3 --output data/demo-predictions

uv run --locked --extra eval --extra test pytest -q
```

The comparison writes `data/demo-baselines/result.json`. Look under `all` for strategy results and paired comparisons, and under `by_scenario` for results by type of selloff. The prediction command writes `data/demo-predictions/benchmark.json`. Each entry in `decisions` includes the estimated buy and sell P&L, the scenario probabilities, and the chosen action (`1` buy, `-1` sell, `0` stay flat). Predictions use the simulated public tape available at the decision tick.

Choose a fresh output directory each time. A range with no eligible selloff still produces a report with `"triggered": 0` and empty strategy summaries. Run either script with `--help` to see its arguments.

[Simulator guide](./docs/simulator.md) covers training the gradient-boosting baseline, running your own simulation in Python, interpreting the outputs, and reproducing the historical comparison.

## What the experiment found

The 1,000-episode development comparison produced 757 eligible events. The SMC² model (S4) averaged **+0.26** simulated net P&L per eligible event, versus **+4.68** for gradient boosting (S5) and **+6.01** for an oracle that could see the simulated hidden state. S5 also performed better when used to screen out risky dip buys. This is a synthetic development result. The simulator is available to reproduce and extend, and real-market research is paused.

## Résumé summary

> Built a reproducible Python market simulator and evaluation harness with NumPy particle filtering and scikit-learn gradient boosting. Compared strategies on 1,000 matched synthetic episodes using fee-adjusted P&L, paired bootstrap intervals, and tail-loss metrics.

## Repository map

- [Market_Feedback_State_Model_Canonical.md](./Market_Feedback_State_Model_Canonical.md)
  The authoritative conceptual specification. Start here.

- [Mathematical_Foundations.md](./Mathematical_Foundations.md)
  Exact mathematical foundations for delay, distributed memory, local stability, stochastic recovery, adaptive networks, nonlinear thresholds, and the MFSM state-space template.

- [Empirical_Finance_Foundations.md](./Empirical_Finance_Foundations.md)
  Finance-side evidence base, mechanism-to-literature mapping, candidate measurements, and the minimum empirical tests required before treating MFSM as predictive.

- [Research_Protocol.md](./Research_Protocol.md)
  Application, extension, falsification, evidence, versioning, and future-LLM discipline for evolving the model without turning it into an unfalsifiable story.

- [Model improvement plan](./docs/mfsm_model_improvement_plan.md)
  Model weaknesses, canonical corrections, distinct sources of error, and remaining work with acceptance criteria. Start here for what to improve next.

- [Research direction, 2026-09-27](./docs/mfsm_research_direction_2026-09-27.md)
  Reassessment of the model, BTC experiments and simulation: sample size is the binding constraint; simulation-first, value of information and required event counts decide any further real-data work.

- [Simulated edge implementation plan](./docs/mfsm_sim_edge_implementation_plan.md)
  Agent-executable tasks T1–T8 with context, rules, interfaces, tests, acceptance and orchestrator decision points.

- [Simulated edge plan](./docs/mfsm_sim_edge_plan.md)
  Stochastic multi-holder extension of the reference economy, an outside trader restricted to the public tape, and paired comparisons of an MFSM model-based trader against naive, flexible and oracle traders. Tests whether MFSM reasoning can yield an edge in its own world and which hidden quantities carry it.

- [BTC edge evaluation plan](./docs/mfsm_btc_edge_evaluation_plan.md)
  Concrete gates for a separate BTC forecast, executable short-or-flat decision and untouched confirmation test.

- [Reference sensitivity and observation result](./docs/mfsm_reference_sensitivity_result.md)
  Frozen synthetic structural comparisons and an explicit case where identical limited observations conceal different market responses.

- [Reference timing result](./docs/mfsm_reference_timing_result.md)
  Synthetic check that buyer funding arriving before a margin deadline can change the outcome in the specified economy.

- [MFSM_Reference_Economy.md](./MFSM_Reference_Economy.md)
  Complete deterministic reference economy with finite budgets, inventory-dependent execution, margin rules, delayed buying, and derived response conditions. Includes executable mathematical checks; parameters are synthetic and uncalibrated.

- [CHANGELOG.md](./CHANGELOG.md)
  Material model changes and preserved definitions, so the framework is not silently redefined after results.

- [artifacts/source_review_extended_2026-09-22.md](./artifacts/source_review_extended_2026-09-22.md)
  Source-by-source audit of the extended finance/control literature that motivated the shock-conditioned response, strategic coordination, constraint-sensitivity, and observation-model revisions.

- [artifacts/independent_review_synthesis_2026-09-22.md](./artifacts/independent_review_synthesis_2026-09-22.md)
  Convergence report from the five independent mathematical, causal-identification, empirical-finance, crypto-quant, and adversarial reviews that motivated the theory-freeze cleanup.

- [artifacts/operationalization_source_audit_2026-09-22.md](./artifacts/operationalization_source_audit_2026-09-22.md)
  Selective audit of the later operationalization draft: incorporates finite-horizon transient amplification, consequence- and flow-profile-qualified absorptive capacity, and stress-state proxy-bias discipline while rejecting universal threshold overclaims.

- [experiments/Experiment_001_Crypto_Liquidation_Response.md](./experiments/Experiment_001_Crypto_Liquidation_Response.md)
  First prespecified empirical program: test whether a narrow MFSM feature set improves 30-minute downside-before-recovery prediction after BTC downside events, with ETH as a strict frozen confirmatory holdout.

- [experiments/Experiment_001_Freeze_Manifest.yaml](./experiments/Experiment_001_Freeze_Manifest.yaml)
  Administrative freeze manifest for the canonical model tag/commit, experiment-spec version/commit, data-feature-label schema versions, freeze timestamp, and first ETH access record.

- [MFSM next steps and agent handoff](./docs/superpowers/plans/2026-09-23-mfsm-next-steps.md)
  Ordered implementation tasks, acceptance criteria, evidence gates, and a copyable prompt for a coding model to begin the BTC pipeline while preserving the ETH holdout.

- [BTC spot reference audit](./artifacts/e001_spot_reference_audit.md)
  Measured quote coverage across three BTC sample days, the approved provisional midpoint rule, and the remaining feed-health and model-evaluation gates. Resume from the [implementation status](./artifacts/e001_implementation_status.md).

- [BTC monthly sample result](./artifacts/e001_monthly_sample_report.md)
  Completed scan of 19 first-of-month days: four nominal episodes, two with supported lockout eligibility, insufficient class support for model evaluation. Includes every sampled day, exclusions, reproducible commands and the next implementation handoff.

- [Continuous BTC capture](./docs/e001_continuous_capture.md)
  Public Binance/Bybit recording without API keys, original messages and receipt clocks, bounded storage, reconnect diagnostics, integrity audits and commands for a fixed forward recording.

- [BTC capture replay](./docs/e001_capture_replay.md)
  Receipt-ordered book/ticker reconstruction, finite-depth coverage and timing checks. Preserves the original clock failure and the successful post-repair capture verification.

- [Live BTC feature pipeline](./docs/e001_live_features.md)
  Receipt-aware trade, liquidity, OI/funding/basis and price summaries; causal normalization shared by B4/MFSM; explicit missing values for unsupported economics and incomplete depth. Includes reproducible diagnostic commands and measured data limits.

- [Next implementation plan](./docs/e001_next_implementation_plan.md)
  Ordered tasks for clock evidence and uncertainty policy, capture recovery, eligible event/label tables and gated model evaluation. Includes file ownership, regression cases, acceptance criteria and a copyable coding-agent handoff.

- [Separate exploratory BTC result](./docs/e001_exploratory_btc_result.md)
  Fixed hourly receipt-time test on 19 free first-of-month BTC sample days. The added sell-pressure interaction gave only a tiny, unstable Brier improvement and did not demonstrate trading edge. The original E001 remains blocked.

- [Free historical BTC spot flow result](./docs/mfsm_free_btc_flow_001_result.md)
  Frozen 38-month public-bar screen with 428 independent price-proxy episodes. On 84 reserved 2026 episodes, adding one taker-sell fraction worsened Brier versus price and volume alone; the L2 mechanism remains untested.

## Epistemic status

MFSM is **not a validated trading system** and is **not a universal fragility score**.

The framework distinguishes four levels of support:

1. established source-domain mechanism;
2. structural financial analogue;
3. empirically supported financial relationship;
4. validated out-of-sample predictive contribution.

Only level 4 would justify treating a component as demonstrated predictive edge. The complete MFSM has not reached level 4.

The 2026-09-24 canonical revision separately evaluates mathematical completeness,
mechanistic validity, predictive usefulness, and decision usefulness. The
reference economy supplies a complete theoretical member; it does not establish
empirical support for its chosen behavioral or valuation rules.

Run the synthetic examples and mathematical checks with:

```bash
uv run --locked python scripts/run_mfsm_reference_economy.py
uv run --locked --extra test pytest -q tests/test_reference_economy.py
```

## How another LLM or research system should use this repository

1. Read the canonical model before proposing extensions.
2. Use the mathematical foundations to preserve the exact meaning of delay, gain, stability, memory, noise, and network propagation.
3. Use the empirical foundations to distinguish finance-supported mechanisms from analogy-derived hypotheses.
4. Follow the research protocol before applying or extending the model.
5. Do not collapse the model into a scalar score without new evidence.
6. Keep **Trend Strength (T)** and **Trend Sustainability (U)** separate from **absolute stressed consequence** \(F_t^{\mathrm{abs}}(\delta,h;\ell_{\mathrm{abs}},\rho)\), incremental causal consequence, and structural susceptibility.
7. Distinguish a disturbance class, the descriptor \(\delta=(c,V,a,d,t_0,p,\nu)\), and the full intervention operator \(\mathfrak I_{\delta}:(\mu_t,\mathcal G)\mapsto(\mu_t^{\delta},\mathcal G^{\delta})\); do not treat an endogenous outcome such as a run or cascade as the intervention itself.
8. Treat **remaining continuation capacity** as a mechanism-indexed family \(\{R_{k,t}^+\}_k\), not one market-wide scalar; keep it separate from **headroom (H)** and **opposing absorptive capacity (R-)**; prefer \(R^-_t(h;\delta,\varepsilon,\varphi)\) when timing, shock type, tolerated consequence, and incoming-flow profile matter.
9. Distinguish current headroom from the local initial-state buffer Jacobian \(\mathbf\Chi_B\), direct intervention sensitivity, and finite-shock buffer response \(\Delta\mathbf B^{\delta}\).
10. Treat delay as a response-time structure or memory kernel when possible, not automatically as one fixed scalar.
11. Require a **closed augmented latent state**: every independently evolving buffer, control state, coordination state, hybrid regime, and necessary delay history must be included. A finite-dimensional state is exact only if the memory law admits a finite-dimensional realization; otherwise label the approximation.
12. Separate the true observation mechanism from the analyst's measurement model; record identification status and plausible observationally equivalent alternatives.
13. Allow strategic complementarity / coordination vulnerability even when no prior trend exists.
14. Treat the conditional counterfactual path law \(\mathcal P_{t,h}^{\delta}\) as the theoretical response object; estimate only decision-relevant projections when practical.
15. Always state the system boundary, intervention operator, amplitude units, horizon, loss orientation, severity functional, measurable proxy, main confounders, falsifier, and identification status.
16. Compare any proposed signal against strong finance-specific baselines **and a flexible nonlinear model using the same raw information set** out of sample.
17. If a natural analogy cannot be mapped to an independently meaningful financial mechanism, discard it.
18. Until the current empirical program is tested, do not add new canonical state variables without a demonstrated theoretical necessity or empirical evidence.

## Current modeling direction

The mature MFSM object is conceptually

$$
\mathcal{M}_t =
\{\mathbf{Z}_t;\mathcal G,\mathcal O\}.
$$

where:

- $\mathbf{Z}_t$: **closed augmented latent dynamic state**;
- $\mathcal G$: fixed structural form plus any explicit exogenous laws;
- $\mathcal O$: true observation mechanism.

Any endogenously or stochastically evolving topology, kernel, coefficient, buffer, coordination state, or hybrid regime required for prediction belongs inside $\mathbf Z_t$ unless it is a predetermined input or has an explicit exogenous law in $\mathcal G$. The local Jacobian $J_t$ and termination classification $M_t^{term}$ are derived objects.

Closure also includes memory: a fixed delay generally requires a history segment rather than an instantaneous finite vector. A finite matrix $J_t$ applies to a justified finite-dimensional realization or a labeled approximation; exact delay stability requires the corresponding history-state analysis.

A disturbance descriptor \(\delta=(c,V,a,d,t_0,p,\nu)\) must be paired with a structural intervention operator on the full counterfactual specification:

$$
\mu_t
=
\mathcal L(\mathbf Z_t\mid\mathcal I_{t^-}),
\qquad
\mathfrak I_{\delta}:
(\mu_t,\mathcal G)
\mapsto
(\mu_t^{\delta},\mathcal G^{\delta}).
$$

This permits pure state-setting interventions, pure structural interventions, and hybrids.

Given that operator, the theoretical response object is the conditional counterfactual path law

$$
\mathcal P_{t,h}^{\delta}
=
\mathcal L(
\mathbf Z_{[t,t+h]}^{\delta}
\mid
\mathcal I_t
).
$$

The mean causal response

$$
\mathbf m_t^{\delta}(s)
=
\mathbb E[
\mathbf Z_{t+s}^{\delta}
-
\mathbf Z_{t+s}^{0}
\mid
\mathcal I_t
]
$$

is one projection of that law. Absolute stressed consequence is defined through a loss-oriented path functional \(\ell_{\mathrm{abs}}\) and risk/severity functional \(\rho\). Incremental causal consequence requires a two-path loss and explicit counterfactual coupling. Structural susceptibility studies how stressed consequence changes as a **standardized** disturbance amplitude varies.

The model should eventually be judged by whether these state descriptions improve out-of-sample discrimination among:

- shock-specific response severity;
- continuation;
- quiet exhaustion;
- controlled counterflow;
- threshold-driven unwind;
- coordination/run transitions;
- cross-asset propagation;

beyond ordinary momentum, volatility, leverage, valuation, liquidity, credit, and network baselines, while remaining robust to alternative measurement specifications.

## Future research

The simulator remains available for future experiments. The completed comparison is a development result. Any confirmatory simulator scoring requires a separately frozen protocol. The BTC experiment has its own [research protocol](./experiments/Experiment_001_Crypto_Liquidation_Response.md) and [freeze manifest](./experiments/Experiment_001_Freeze_Manifest.yaml).

## Change discipline

When extending the repository:

- preserve causal definitions;
- distinguish theorem/model result from analogy and empirical evidence;
- state assumptions beside equations;
- preserve failed or rejected mappings;
- add measurement and falsification criteria for every new state variable;
- avoid retrospective explanations that cannot be prospectively tested.
