# MFSM simulator guide

Start with the [README quickstart](../README.md#run-the-simulator) to set up the locked Python environment. Run these examples from the repository root and choose fresh output directories. The simulator generates the episodes as it runs.

```bash
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
```

## How an episode works

Each seed generates a market with a dealer, leveraged holders, delayed buyers, and noisy trading flow. A scenario can inject news, combine news with fragile holder positions, force a liquidity sale, or leave the market without a scheduled shock. The public tape publishes a mark price, total volume, and signed volume each tick.

By default the decision follows a 2% decline over five ticks, with a one-tick decision delay. A strategy can buy five units, sell five units, or stay flat. The simulator attempts to unwind after 30 ticks, charges five basis points on executed trades, and marks any residual position. Only episodes with a trigger and enough remaining ticks for execution enter the strategy summaries. Strategies share the path before the decision and use the same random draws after it. Each trade evolves its own copy of the decision state, so it can affect execution and the subsequent path.

| Strategy | Decision inputs |
| --- | --- |
| S0 flat, S1 buy the dip, S2 sell the dip | The drop trigger |
| S3 flow rule | Recent returns and signed trading volume |
| S4 MFSM | Public tape, a prior over hidden market states, and model-based forward rollouts |
| S5 gradient boosting | Features derived from the same public tape. Separate regressors estimate buy and sell P&L |
| S6 oracle | The true simulated state and transition law, with independent draws for future noise |

See [scenario generation](../src/mfsm_sim/scenarios.py), [market dynamics](../src/mfsm_sim/world.py), [paired execution](../src/mfsm_sim/harness.py), [particle inference](../src/mfsm_sim/smc.py), and [learning](../src/mfsm_sim/learning.py) for the implementation.

## Run a prediction in Python

This example passes a custom trading fee. The expected buy and sell P&Ls are forecasts at the decision tick. The realized P&L comes from advancing the simulator after the decision.

```bash
uv run --locked --extra eval python - <<'PY'
from mfsm_sim.filter import FilterConfig, MFSMTrader
from mfsm_sim.harness import TradeSpec, run_paired_episode
from mfsm_sim.strategies import BuyDip, Flat

trader = MFSMTrader(FilterConfig(
    method="smc2", backend="numpy", n_particles=32, state_particles=4, rollouts=2,
))
result = run_paired_episode(1, [Flat(), BuyDip(), trader], TradeSpec(fee_bps=2.0))
if result["triggered"]:
    prediction = trader.last_diagnostics
    print("Expected buy P&L:", prediction["buy_expected_pnl"])
    print("Expected sell P&L:", prediction["sell_expected_pnl"])
    print("Scenario probabilities:", prediction["posterior_scenario_weights"])
    print("Chosen action:", result["actions"][trader.name])
    print("Realized P&L by strategy:", result["pnl"])
else:
    print("No eligible decision for this episode.")
PY
```

To try another strategy, implement `Strategy.decide(tape, spec)` and pass the strategy to `run_paired_episode`. To change the generated market, pass a custom `Priors` to the harness and the same prior to the model if you intend to test a correctly specified filter. The comparison CLI uses the declared default priors and trade specification.

## Train and run a small S5 demo

```bash
uv run --locked --extra eval python scripts/train_mfsm_sim_flexible.py \
  --fit-count 120 --validation-count 60 --output data/demo-s5

uv run --locked --extra eval python scripts/run_mfsm_sim_edge.py \
  --start 0 --count 12 --flexible-model data/demo-s5/model.pkl \
  --risk-control --output data/demo-with-s5/result.json
```

`training_report.json` records the fit and selection ranges, input features, and validation scores. `model.pkl` is the fitted model. Only load a pickle that you built locally or obtained from a source you trust. Evaluation seeds must be outside both fit and selection ranges. The CLI accepts development seeds from 0 through 999,999.

## Read the reports

- `benchmark.json` records each triggered episode's prediction, chosen action, filter diagnostics, and the simulator's true scenario for evaluation. `not_identified` flags cases where the filter abstained under its identification rule. A flat action can also occur when the forecast payoff is too low.
- `result.json` records the number of episodes and triggers, the trade specification, and strategy summaries overall and by scenario. P&L is in synthetic cash units. The mean includes zero P&L for flat decisions on eligible events.
- `paired_minus` compares two strategies episode by episode and reports a 95% paired bootstrap interval. `cvar_5pct` averages the lowest 5% of eligible episode P&Ls, rounded down to a minimum of one episode. `trade_rate` is the fraction of eligible episodes with a non-flat decision.
- With `--risk-control`, a dip-buy veto buys only when the designated strategy would buy and stays flat otherwise. The report includes its performance and the worst episode for each strategy.

## Reproduce the historical comparison

The recorded run compared 1,000 development episodes, of which 757 triggered. S5 fitted on seeds 10,000–14,999 and selected on 15,000–19,999. S4 scored 12 configurations on 15,000–15,299. The pilot timed eight-rollout variants and triggered the recorded four-rollout fallback. The selected S4 used 200 structures, eight inner state particles, a 15 bp price observation band, volume and signed-volume bands of 2, a 0.50 block-move probability, and a zero no-trade margin.

| Strategy | Mean net P&L | Trade rate | Mean P&L of the worst 5% |
| --- | ---: | ---: | ---: |
| S0 flat | 0.00 | 0.0% | 0.00 |
| S1 buy dip | -0.67 | 100.0% | -18.46 |
| S2 sell dip | -3.74 | 100.0% | -37.24 |
| S3 flow rule | -0.44 | 97.2% | -18.46 |
| S4 MFSM | +0.26 | 76.0% | -30.64 |
| S5 gradient boosting | +4.68 | 74.0% | -9.70 |
| S6 state oracle | +6.01 | 78.9% | -2.47 |
| S1 with S3 veto | -0.44 | 97.0% | -18.46 |
| S1 with S4 veto | +1.28 | 19.6% | -7.70 |
| S1 with S5 veto | +3.46 | 29.3% | -1.52 |

The paired S4 minus S5 difference was **−4.43** with a 95% interval of **[−5.48, −3.47]**. Excluding seeds 0–49, which had been inspected during filter diagnosis, gave **−4.55 [−5.67, −3.52]**. Both slices are development results. S4 used more computation and underperformed S5 as both a standalone strategy and a veto. The different selection sample sizes limit what this run can say about other S4 configurations. Real-market performance remains unknown.

These commands regenerate the local models and reports using the recorded design. The original S4 selection and paired report took about 35 and 32 minutes respectively on the development machine. Allow additional time for S5 training. Run one job at a time.

```bash
uv run --locked --extra eval python scripts/train_mfsm_sim_flexible.py \
  --output data/repro-s5

uv run --locked --extra eval python scripts/select_mfsm_sim_s4.py \
  --output data/repro-s4
```

The S4 selection writes `pilot.json`, `selection_report.json`, and `s4_config.json`. It reuses the recorded pilot to keep the grid fixed across machines. The selection report records the measured runtime on your machine. Continue to the full report if `selection_timing.gate_failed` in `s4_config.json` is false. The gate applies to the selected filter's projected runtime over 1,000 episodes. The final comparison includes the other strategies as well.

```bash
uv run --locked --extra eval python scripts/run_mfsm_sim_edge.py \
  --start 0 --count 1000 --oracle-rollouts 16 \
  --flexible-model data/repro-s5/model.pkl --s4-config data/repro-s4/s4_config.json \
  --risk-control --secondary-start 50 --output data/repro-comparison/result.json
```

The report includes the whole run and the secondary slice from seeds 50–999. The runner checks seed separation, the trade specification, and S4's recorded priors and source hashes. Generated models and reports live under the git-ignored `data/` directory. See the [experiment design](mfsm_sim_edge_plan.md) and [implementation record](mfsm_sim_edge_implementation_plan.md) for the research design and earlier results.
