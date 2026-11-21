"""Select S4's declared configuration on development seeds.

Synthetic and uncalibrated: this is an equal-budget development selection, not
evidence of real-market performance. Four filters are declared before any run;
three no-trade margins are cached per filter, giving twelve configurations.
Realized P&L reuses the harness's paired buy and sell executions, so a cached
margin is exactly the action the trader would have taken.
"""

import argparse
from dataclasses import asdict, replace
import hashlib
import json
from math import isfinite
from pathlib import Path
from statistics import fmean
from time import perf_counter

from mfsm_sim.filter import FilterConfig, MFSMTrader, action_from_expected_pnl
from mfsm_sim.harness import Strategy, TradeSpec, run_paired_episode
from mfsm_sim.scenarios import Priors
from mfsm_sim.strategies import BuyDip, SellDip


ROOT = Path(__file__).resolve().parents[1]
DEV_SEED_STOP = 1_000_000
SELECTION_SEEDS = range(15_000, 15_300)
PILOT_SEEDS = range(20_000, 20_010)
PILOT_THRESHOLD_SECONDS = 1800.0
# Recorded phase-1 pilot on seeds 20000-20009. Selection reuses this
# measurement instead of re-timing, so the grid cannot flip on timing noise.
PILOT_RESULT = {
    "seed_range_half_open": [20_000, 20_010],
    "episodes": 10,
    "threshold_seconds": PILOT_THRESHOLD_SECONDS,
    "projected_1000_episode_seconds": 2140.247814997565,
    "projection_method": ("measured wall time per K8 filter / episode count * 1000; "
                          "maximum over the two band pairs"),
    "fallback_used": True,
    "filters": [
        {"band": [0.0025, 3.0], "rollouts": 8, "global_move_prob": 0.35,
         "episodes": 10, "triggered": 7, "seconds": 21.40247814997565,
         "projected_1000_episode_seconds": 2140.247814997565},
        {"band": [0.0015, 2.0], "rollouts": 8, "global_move_prob": 0.35,
         "episodes": 10, "triggered": 7, "seconds": 20.92217240104219,
         "projected_1000_episode_seconds": 2092.217240104219},
    ],
}
MARGINS = (0.0, 0.5, 1.0)
BAND_PAIRS = ((0.0025, 3.0), (0.0015, 2.0))
# Declared before any run. Ties keep the first declared configuration.
PRIMARY_GRID = tuple((band, rollouts, 0.35)
                     for band in BAND_PAIRS for rollouts in (4, 8))
# Predeclared fallback when the K8 pilot projects above the runtime gate.
FALLBACK_GRID = tuple((band, 4, global_move_prob)
                      for band in BAND_PAIRS for global_move_prob in (0.35, 0.50))
SOURCE_FILES = (
    "src/mfsm_sim/filter.py",
    "src/mfsm_sim/smc.py",
    "src/mfsm_sim/batch.py",
    "src/mfsm_sim/scenarios.py",
    "src/mfsm_sim/harness.py",
    "src/mfsm_sim/strategies.py",
    "src/mfsm_sim/world.py",
    "scripts/select_mfsm_sim_s4.py",
)


def validate_development_seeds(seeds):
    """Materialize and validate all seeds before running any episode."""
    seeds = tuple(seeds)
    if any(type(seed) is not int or not 0 <= seed < DEV_SEED_STOP for seed in seeds):
        raise ValueError("only integer development seeds in [0, 1000000) are allowed")
    return seeds


def build_filter_config(band, rollouts, global_move_prob):
    """Declared common settings; only the grid dimensions vary."""
    mark_band, volume_band = band
    return FilterConfig(
        n_particles=200, state_particles=8, rollouts=rollouts,
        global_move_prob=global_move_prob, shared_stratum_draws=True,
        disagreement_bounds=(0.35, 0.65), seed=0, method="smc2", backend="numpy",
        mark_band=mark_band, volume_band=volume_band,
        signed_volume_band=volume_band,
    )


class _Capture(Strategy):
    """Record the causal decision tape without trading."""

    name = "capture"

    def __init__(self):
        self.tape = None

    def decide(self, tape, spec):
        self.tape = tape
        return 0


def episode_inputs(seed, spec, priors):
    """Paired buy/sell outcomes and the public tape for one triggered episode.

    The harness executes both actions on the same decision world and future
    draws, so a cached S4 action maps to exactly one of these outcomes.
    """
    capture = _Capture()
    row = run_paired_episode(seed, [capture, BuyDip(), SellDip()], spec, priors)
    if not row["triggered"]:
        return None
    return {"seed": seed, "tape": capture.tape,
            "buy_pnl": row["pnl"][BuyDip.name],
            "sell_pnl": row["pnl"][SellDip.name]}


def collect_inputs(seeds, spec, priors):
    inputs = []
    for seed in seeds:
        item = episode_inputs(seed, spec, priors)
        if item is not None:
            inputs.append(item)
    return inputs


def pilot_fallback_used(projected_seconds, threshold_seconds):
    """Strict gate: a projection equal to the threshold still passes."""
    return projected_seconds > threshold_seconds


def run_pilot(seeds, spec, priors, threshold_seconds):
    """Time the declared K8 filters before selection; never tunes on results."""
    seeds = validate_development_seeds(seeds)
    measurements = []
    for band in BAND_PAIRS:
        config = build_filter_config(band, 8, 0.35)
        trader = MFSMTrader(config, priors)
        start = perf_counter()
        triggered = 0
        for seed in seeds:
            item = episode_inputs(seed, spec, priors)
            if item is None:
                continue
            triggered += 1
            trader.decide(item["tape"], spec)
        elapsed = perf_counter() - start
        measurements.append({
            "band": list(band), "rollouts": 8, "global_move_prob": 0.35,
            "episodes": len(seeds), "triggered": triggered,
            "seconds": elapsed,
            "projected_1000_episode_seconds": elapsed / len(seeds) * 1000,
        })
        print(f"pilot band={band} seconds={elapsed:.2f}", flush=True)
    projected = max(item["projected_1000_episode_seconds"] for item in measurements)
    return {
        "seed_range_half_open": [seeds[0], seeds[-1] + 1],
        "episodes": len(seeds),
        "threshold_seconds": threshold_seconds,
        "projected_1000_episode_seconds": projected,
        "projection_method": ("measured wall time per K8 filter / episode count * 1000; "
                              "maximum over the two band pairs"),
        "fallback_used": pilot_fallback_used(projected, threshold_seconds),
        "filters": measurements,
    }


def choose_grid(pilot):
    if pilot["fallback_used"]:
        return "fallback", FALLBACK_GRID
    return "primary", PRIMARY_GRID


def validation_metrics(records, margin, bounds, episodes):
    """Realized net P&L per triggered episode, flat decisions included."""
    if not records:
        raise ValueError("selection needs at least one triggered episode")
    pnl, actions = [], []
    for record in records:
        action, _not_identified = action_from_expected_pnl(
            record["buy"], record["sell"], record["probability"], margin, bounds)
        actions.append(action)
        pnl.append(record["buy_pnl"] if action == 1
                   else record["sell_pnl"] if action == -1 else 0.0)
    traded = [value for value, action in zip(pnl, actions) if action]
    return {
        "mean_pnl": fmean(pnl),
        "mean_pnl_all_episodes": sum(pnl) / episodes,
        "trade_rate": len(traded) / len(pnl),
        "hit_rate_when_trading": fmean(value > 0 for value in traded) if traded else None,
        "cvar_5pct": fmean(sorted(pnl)[:max(1, len(pnl) // 20)]),
        "worst_pnl": min(pnl),
        "action_counts": {"flat": actions.count(0), "buy": actions.count(1),
                          "sell": actions.count(-1)},
        "not_identified_count": sum(record["not_identified"] for record in records),
        "mean_structural_ess": fmean(record["structural_ess"] for record in records),
        "mean_maximum_structure_weight": fmean(
            record["maximum_structure_weight"] for record in records),
    }


def choose_configuration(trials):
    """Strict improvement preserves the first declared configuration on ties."""
    best_index, best_mean = None, float("-inf")
    for trial in trials:
        mean = trial["validation"]["mean_pnl"]
        if mean > best_mean:
            best_index, best_mean = trial["configuration_index"], mean
    if best_index is None:
        raise ValueError("selection needs at least one configuration")
    return best_index


def selection_timing(filters, decision_seconds, tape_seconds, episodes, chosen_index, trials):
    """Per-filter wall time, including an equal share of common tape generation."""
    chosen_filter = trials[chosen_index]["filter_index"]
    per_filter = []
    for index, config in enumerate(filters):
        attributed = decision_seconds[index] + tape_seconds / len(filters)
        per_filter.append({
            "filter_index": index,
            "band": [config.mark_band, config.volume_band],
            "rollouts": config.rollouts,
            "global_move_prob": config.global_move_prob,
            "decision_seconds": decision_seconds[index],
            "attributed_seconds": attributed,
            "projected_1000_episode_seconds": attributed / episodes * 1000,
        })
    chosen_projection = per_filter[chosen_filter]["projected_1000_episode_seconds"]
    return {
        "common_tape_seconds": tape_seconds,
        "episodes": episodes,
        "filters": per_filter,
        "chosen_filter_index": chosen_filter,
        "chosen_projected_1000_episode_seconds": chosen_projection,
        "gate_seconds": PILOT_THRESHOLD_SECONDS,
        "gate_failed": chosen_projection > PILOT_THRESHOLD_SECONDS,
        "projection_method": ("(filter decision seconds + equal share of common "
                              "tape-generation seconds) / selection episodes * 1000"),
    }


def run_selection(inputs, grid, spec, priors, episodes, tape_seconds=0.0):
    """One inference per filter and seed; margins are evaluated from the cache."""
    filters = [build_filter_config(*entry) for entry in grid]
    traders = [MFSMTrader(config, priors) for config in filters]
    records = [[] for _ in filters]
    decision_seconds = [0.0] * len(filters)
    for position, item in enumerate(inputs):
        for index, trader in enumerate(traders):
            start = perf_counter()
            trader.decide(item["tape"], spec)
            decision_seconds[index] += perf_counter() - start
            diagnostics = trader.last_diagnostics
            records[index].append({
                "seed": item["seed"],
                "buy_pnl": item["buy_pnl"], "sell_pnl": item["sell_pnl"],
                "buy": diagnostics["buy_expected_pnl"],
                "sell": diagnostics["sell_expected_pnl"],
                "probability": diagnostics["p_buy_beats_sell"],
                "not_identified": diagnostics["not_identified"],
                "structural_ess": diagnostics["structural_ess"],
                "maximum_structure_weight": diagnostics["maximum_structure_weight"],
            })
        if (position + 1) % 25 == 0 or position + 1 == len(inputs):
            print(f"selection {position + 1}/{len(inputs)} triggered episodes", flush=True)
    trials = []
    for filter_index, config in enumerate(filters):
        for margin in MARGINS:
            trials.append({
                "configuration_index": len(trials),
                "filter_index": filter_index,
                "band": [config.mark_band, config.volume_band],
                "rollouts": config.rollouts,
                "global_move_prob": config.global_move_prob,
                "margin": margin,
                "validation": validation_metrics(records[filter_index], margin,
                                                 config.disagreement_bounds, episodes),
            })
    chosen_index = choose_configuration(trials)
    timing = selection_timing(filters, decision_seconds, tape_seconds, episodes,
                              chosen_index, trials)
    return trials, chosen_index, timing


def source_hashes():
    return {relative: hashlib.sha256((ROOT / relative).read_bytes()).hexdigest()
            for relative in SOURCE_FILES}


def build_s4_config(trial, spec, priors, selection_seeds, pilot_seeds, hashes, timing=None):
    """The runner-facing artifact: settings, provenance and seed ranges."""
    config = replace(build_filter_config(tuple(trial["band"]), trial["rollouts"],
                                         trial["global_move_prob"]),
                     margin=trial["margin"])
    artifact = {
        "status": "development_diagnostic_synthetic_uncalibrated",
        "purpose": "equal-budget S4 configuration selected on development seeds",
        "filter_config": asdict(config),
        "margin": config.margin,
        "trade_spec": asdict(spec),
        "priors": json.loads(json.dumps(asdict(priors))),
        "selection_seed_range": [selection_seeds[0], selection_seeds[-1] + 1],
        "pilot_seed_range": [pilot_seeds[0], pilot_seeds[-1] + 1],
        "configuration_count": len(MARGINS) * len(PRIMARY_GRID),
        "chosen_configuration_index": trial["configuration_index"],
        "selection_metric": "mean realized net P&L per triggered episode, flat included",
        "tie_break": "first declared configuration",
        "source_sha256": hashes,
    }
    if timing is not None:
        artifact["selection_timing"] = timing
    return artifact


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new output directory")
    parser.add_argument("--pilot-threshold-seconds", type=float,
                        default=PILOT_THRESHOLD_SECONDS)
    parser.add_argument("--pilot-only", action="store_true",
                        help="write the recorded pilot provenance and stop")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("--output must be a new directory; refusing to overwrite existing output")
    if not isfinite(args.pilot_threshold_seconds) or args.pilot_threshold_seconds <= 0:
        parser.error("pilot threshold must be finite and positive")
    spec, priors = TradeSpec(), Priors()
    selection_seeds = validate_development_seeds(SELECTION_SEEDS)
    pilot_seeds = validate_development_seeds(PILOT_SEEDS)
    if max(selection_seeds[0], pilot_seeds[0]) < min(selection_seeds[-1] + 1,
                                                     pilot_seeds[-1] + 1):
        parser.error("selection and pilot seed ranges must not overlap")
    # Exclusive creation before any expensive work; never overwrite an artifact.
    args.output.mkdir(parents=True, exist_ok=False)
    pilot = PILOT_RESULT
    (args.output / "pilot.json").write_text(
        json.dumps(pilot, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8")
    if args.pilot_only:
        print(json.dumps(pilot, indent=2, sort_keys=True, allow_nan=False))
        return
    grid_name, grid = choose_grid(pilot)
    start = perf_counter()
    inputs = collect_inputs(selection_seeds, spec, priors)
    tape_seconds = perf_counter() - start
    if not inputs:
        raise SystemExit("selection range has no triggered episodes")
    trials, chosen_index, timing = run_selection(inputs, grid, spec, priors,
                                                 len(selection_seeds), tape_seconds)
    hashes = source_hashes()
    report = {
        "status": "development_diagnostic_synthetic_uncalibrated",
        "purpose": "equal-budget S4 configuration selection",
        "seed_ranges_half_open": {
            "selection": [selection_seeds[0], selection_seeds[-1] + 1],
            "pilot": [pilot_seeds[0], pilot_seeds[-1] + 1],
        },
        "episodes": {"selection": len(selection_seeds), "pilot": len(pilot_seeds)},
        "triggered": {"selection": len(inputs)},
        "trade_spec": asdict(spec),
        "priors": json.loads(json.dumps(asdict(priors))),
        "configuration_count": len(trials),
        "filter_count": len(grid),
        "margins": list(MARGINS),
        "grid": grid_name,
        "grid_declaration": [
            {"band": list(band), "rollouts": rollouts, "global_move_prob": global_move_prob}
            for band, rollouts, global_move_prob in grid],
        "pilot": pilot,
        "timing": timing,
        "selection_metric": "mean realized net P&L per triggered episode, flat included",
        "tie_break": "first declared configuration",
        "configurations": trials,
        "chosen_configuration_index": chosen_index,
        "chosen_config": {key: trials[chosen_index][key] for key in
                          ("filter_index", "band", "rollouts", "global_move_prob", "margin")},
        "chosen_validation": trials[chosen_index]["validation"],
        "source_sha256": hashes,
        "config_file": "s4_config.json",
    }
    report_text = json.dumps(report, indent=2, sort_keys=True, allow_nan=False)
    report_bytes = (report_text + "\n").encode("utf-8")
    (args.output / "selection_report.json").write_bytes(report_bytes)
    config = build_s4_config(trials[chosen_index], spec, priors, selection_seeds,
                             pilot_seeds, hashes, timing)
    config["selection_report_sha256"] = hashlib.sha256(report_bytes).hexdigest()
    (args.output / "s4_config.json").write_text(
        json.dumps(config, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8")
    if timing["gate_failed"]:
        print(f"runtime gate failed: chosen projection "
              f"{timing['chosen_projected_1000_episode_seconds']:.1f} s/1000 > "
              f"{timing['gate_seconds']:.1f} s/1000; stop before reporting", flush=True)
    print(report_text)


if __name__ == "__main__":
    main()
