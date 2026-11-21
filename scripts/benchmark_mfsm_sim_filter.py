"""Time the S4 nested filter on development episodes, without tuning.

Synthetic and uncalibrated: this benchmark measures runtime and posterior
identification diagnostics, not evidence of real-market performance.
"""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
from statistics import fmean, median
from time import perf_counter

from mfsm_sim.filter import FilterConfig, MFSMTrader
from mfsm_sim.harness import TradeSpec, run_paired_episode
from mfsm_sim.scenarios import Priors


class TimedTrader(MFSMTrader):
    def __init__(self, config, priors):
        super().__init__(config, priors)
        self.decision_seconds = []

    def decide(self, tape, spec):
        start = perf_counter()
        action = super().decide(tape, spec)
        self.decision_seconds.append(perf_counter() - start)
        return action


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new output directory")
    parser.add_argument("--seed-start", type=int, default=0)
    parser.add_argument("--seeds", type=int, default=50)
    parser.add_argument("--particles", type=int, default=200)
    parser.add_argument("--rollouts", type=int, default=4)
    parser.add_argument("--state-particles", type=int, default=8)
    parser.add_argument("--backend", choices=("scalar", "numpy"), default="numpy")
    parser.add_argument("--method", choices=("nested", "smc2"), default="smc2")
    parser.add_argument("--move-interval", type=int, default=20)
    parser.add_argument("--move-steps", type=int, default=1)
    parser.add_argument("--proposal-scale", type=float, default=0.05)
    parser.add_argument("--auxiliary-refresh", type=float, default=0.25)
    parser.add_argument("--global-move-prob", type=float, default=0.0)
    parser.add_argument("--shared-stratum-draws", action="store_true")
    parser.add_argument("--filter-seed", type=int, default=0)
    parser.add_argument("--mark-band", type=float, default=0.0005)
    parser.add_argument("--volume-band", type=float, default=1.0)
    parser.add_argument("--signed-volume-band", type=float, default=1.0)
    parser.add_argument("--margin", type=float, default=0.0)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("--output must be a new directory; refusing to overwrite existing output")
    if args.seeds <= 0:
        parser.error("episode count must be positive")
    seeds = range(args.seed_start, args.seed_start + args.seeds)
    if seeds.start < 0 or seeds.stop > 1_000_000:
        parser.error("benchmark accepts development seeds 0 .. 999999 only")
    try:
        config = FilterConfig(
            n_particles=args.particles, rollouts=args.rollouts,
            state_particles=args.state_particles,
            backend=args.backend,
            method=args.method, move_interval=args.move_interval, move_steps=args.move_steps,
            proposal_scale=args.proposal_scale, auxiliary_refresh=args.auxiliary_refresh,
            global_move_prob=args.global_move_prob,
            shared_stratum_draws=args.shared_stratum_draws,
            mark_band=args.mark_band, volume_band=args.volume_band,
            signed_volume_band=args.signed_volume_band, margin=args.margin,
            seed=args.filter_seed,
        )
    except ValueError as exc:
        parser.error(str(exc))
    priors, spec = Priors(), TradeSpec()
    if config.method == "smc2":
        if config.backend != "numpy":
            parser.error("SMC2 requires the numpy backend")
        if config.n_particles < sum(w > 0 for w in priors.scenario_weights):
            parser.error("SMC2 needs at least one structure per positive-prior scenario")
    # Create exclusively before any expensive work; never overwrite an artifact.
    args.output.mkdir(parents=True, exist_ok=False)
    trader = TimedTrader(config, priors)
    decisions, episode_times = [], []
    start = perf_counter()
    for seed in seeds:
        trader.last_diagnostics = None
        episode_start = perf_counter()
        row = run_paired_episode(seed, [trader], spec, priors)
        episode_seconds = perf_counter() - episode_start
        episode_times.append(episode_seconds)
        if row["triggered"]:
            posterior = trader.last_diagnostics["posterior_scenario_weights"]
            true_scenario = row.get("scenario")
            decisions.append({
                "seed": seed, "decision_tick": row.get("decision_tick"),
                "episode_seconds": episode_seconds,
                "decision_seconds": trader.decision_seconds[-1],
                "diagnostics": trader.last_diagnostics,
                # Harness truth is read only after the public decision, for
                # evaluation. It never enters the filter or its configuration.
                "evaluation": {
                    "true_scenario": true_scenario,
                    "highest_mass_scenario": max(posterior, key=posterior.get),
                    "true_scenario_mass": posterior.get(true_scenario),
                },
            })
        print(f"episode {len(episode_times)}/{len(seeds)} seed={seed} "
              f"triggered={row['triggered']} seconds={episode_seconds:.3f}", flush=True)
    elapsed = perf_counter() - start
    projected = elapsed / len(seeds) * 1000
    decision_times = trader.decision_seconds
    report = {
        "status": "development_diagnostic_synthetic_uncalibrated",
        "seed_range_half_open": [seeds.start, seeds.stop],
        "episodes": len(seeds), "triggered": len(decisions),
        "config": asdict(config), "priors": asdict(priors), "trade_spec": asdict(spec),
        "configuration_count": 1, "purpose": "performance_gate_before_tuning",
        "timing": {
            "total_seconds": elapsed,
            "mean_episode_seconds": fmean(episode_times),
            "total_decision_seconds": sum(decision_times),
            "mean_decision_seconds": fmean(decision_times) if decision_times else None,
            "median_decision_seconds": median(decision_times) if decision_times else None,
            "max_decision_seconds": max(decision_times) if decision_times else None,
            "projected_1000_episode_seconds": projected,
            "projection_method": "total measured wall time / episode count * 1000",
            "threshold_seconds": 1800,
            "orchestrator_decision_required": projected > 1800,
        },
        "identification": {
            "not_identified_count": sum(d["diagnostics"]["not_identified"] for d in decisions),
            "mean_unique_structural_particles": fmean(
                d["diagnostics"]["unique_structural_particles"] for d in decisions
            ) if decisions else None,
            "mean_structural_ess": fmean(
                d["diagnostics"]["structural_ess"] for d in decisions
            ) if decisions else None,
            "median_structural_ess": median(
                d["diagnostics"]["structural_ess"] for d in decisions
            ) if decisions else None,
            "mean_maximum_structure_weight": fmean(
                d["diagnostics"]["maximum_structure_weight"] for d in decisions
            ) if decisions else None,
            "structural_ess_below_two_count": sum(
                d["diagnostics"]["structural_ess"] < 2 for d in decisions),
            "truth_label_count": sum(d["evaluation"]["true_scenario"] is not None
                                      for d in decisions),
            "top_scenario_match_count": sum(
                d["evaluation"]["true_scenario"] == d["evaluation"]["highest_mass_scenario"]
                for d in decisions if d["evaluation"]["true_scenario"] is not None),
            "action_counts": {str(action): sum(d["diagnostics"]["action"] == action
                                              for d in decisions) for action in (-1, 0, 1)},
        },
        "episode_seconds": episode_times,
        "decisions": decisions,
    }
    text = json.dumps(report, indent=2, sort_keys=True, allow_nan=False)
    (args.output / "benchmark.json").write_text(text + "\n", encoding="utf-8")
    print(text)
    if projected > 1800:
        print("Performance gate exceeded: stop for orchestrator decision before tuning.", flush=True)


if __name__ == "__main__":
    main()
