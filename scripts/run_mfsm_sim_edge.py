"""Development runs of MFSM-SIM-EDGE (docs/mfsm_sim_edge_plan.md).

Only development seeds are allowed until a frozen protocol exists. Output is a
synthetic, uncalibrated development diagnostic, never a market or edge claim.
"""

import argparse
from collections import defaultdict
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
from random import Random
from statistics import fmean, pstdev

from mfsm_sim.filter import FilterConfig, MFSMTrader
from mfsm_sim.harness import OracleStrategy, TradeSpec, run_paired_episode
from mfsm_sim.scenarios import Priors
from mfsm_sim.strategies import BuyDip, Flat, FlexibleLearner, FlowRule, SellDip


ROOT = Path(__file__).resolve().parents[1]
DEV_SEEDS = range(0, 1_000_000)
BOOTSTRAP = 2000
S4_DIAGNOSTIC_FIELDS = (
    "action", "not_identified", "p_buy_beats_sell", "buy_expected_pnl",
    "sell_expected_pnl", "structural_ess", "minimum_structural_ess",
    "maximum_structure_weight", "unique_structural_particles",
    "particle_diversity", "resampling_count", "posterior_scenario_weights",
    "move_attempts", "move_accepts", "accepted_structure_changes",
    "replay_transition_count",
)


def paired_interval(differences, seed=0):
    rng = Random(f"mfsm-sim-edge/bootstrap/{seed}")
    n = len(differences)
    means = sorted(fmean(rng.choices(differences, k=n)) for _ in range(BOOTSTRAP))
    return means[int(0.025 * BOOTSTRAP)], means[int(0.975 * BOOTSTRAP) - 1]


def add_vetoed_strategies(rows, selectors):
    """Reuse the paired buy P&L when a selector buys; otherwise remain flat.

    Read the recorded action so stateful selectors are never asked twice.
    Every strategy has the same decision state and trade spec in the harness.
    """
    names = [f"S1_vetoed_by_{selector}" for selector in selectors]
    for row in rows:
        if not row["triggered"]:
            continue
        for selector, name in zip(selectors, names):
            buys = row["actions"][selector] == 1
            row["actions"][name] = int(buys)
            row["pnl"][name] = row["pnl"]["S1_buy_dip"] if buys else 0.0
    return names


def validate_flexible_model(model, seeds, spec):
    """Keep development reporting separate from fitting and model selection."""
    if model.trade_spec != spec:
        raise SystemExit("flexible model trade spec does not match this run")
    for bounds in (model.fit_seed_range, model.selection_seed_range):
        if bounds is None:
            raise SystemExit("flexible model must record fitting and selection seed ranges")
        if max(seeds.start, bounds[0]) < min(seeds.stop, bounds[1]):
            raise SystemExit("reporting seeds overlap flexible model fitting or selection seeds")


def load_s4_config(path):
    try:
        config = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"cannot read S4 config: {exc}")
    if not isinstance(config, dict):
        raise SystemExit("S4 config must be a JSON object")
    return config


def validate_s4_config(config, seeds, spec, priors):
    """Reject stale, mismatched or overlapping S4 selection artifacts."""
    if config.get("status") != "development_diagnostic_synthetic_uncalibrated":
        raise SystemExit("S4 config is not a development diagnostic")
    try:
        settings = dict(config["filter_config"])
        settings["disagreement_bounds"] = tuple(settings["disagreement_bounds"])
        filter_config = FilterConfig(**settings)
    except (KeyError, TypeError, ValueError) as exc:
        raise SystemExit(f"S4 config filter settings are invalid: {exc}")
    if filter_config.method != "smc2" or filter_config.backend != "numpy":
        raise SystemExit("S4 config must use the declared SMC2 NumPy method")
    if config.get("margin") != filter_config.margin:
        raise SystemExit("S4 config margin does not match its filter settings")
    if config.get("trade_spec") != asdict(spec):
        raise SystemExit("S4 config trade spec does not match this run")
    if config.get("priors") != json.loads(json.dumps(asdict(priors))):
        raise SystemExit("S4 config priors do not match this run")
    for key in ("selection_seed_range", "pilot_seed_range"):
        bounds = config.get(key)
        if (not isinstance(bounds, list) or len(bounds) != 2
                or any(type(value) is not int for value in bounds)
                or not 0 <= bounds[0] < bounds[1] <= DEV_SEEDS.stop):
            raise SystemExit(f"S4 config must record a development {key}")
        if max(seeds.start, bounds[0]) < min(seeds.stop, bounds[1]):
            raise SystemExit(f"reporting seeds overlap S4 {key}")
    hashes = config.get("source_sha256")
    if not isinstance(hashes, dict) or not hashes:
        raise SystemExit("S4 config must record source hashes")
    for relative, expected in hashes.items():
        path = (ROOT / relative).resolve()
        if not path.is_relative_to(ROOT) or not path.is_file():
            raise SystemExit(f"S4 config references a missing source file: {relative}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise SystemExit(f"S4 config source hash mismatch: {relative}")
    return filter_config


def capture_ratio(summary, numerator="S4_mfsm", denominator="S6_state_oracle"):
    """Mean P&L relative to the oracle; undefined when the oracle mean is zero."""
    if numerator not in summary or denominator not in summary:
        return None
    base = summary[denominator]["mean_pnl"]
    if abs(base) < 1e-12:
        return None
    return summary[numerator]["mean_pnl"] / base


def summarize_s4_diagnostics(diagnostics):
    """Aggregate S4 inference diagnostics; hidden truth is never read here."""
    if not diagnostics:
        return {"episodes": 0}
    entries = [{"seed": seed, **{field: value.get(field)
                                 for field in S4_DIAGNOSTIC_FIELDS}}
               for seed, value in sorted(diagnostics.items())]
    actions = [entry["action"] for entry in entries]
    attempted, accepted = defaultdict(int), defaultdict(int)
    for entry in entries:
        for kind, count in (entry["move_attempts"] or {}).items():
            attempted[kind] += count
        for kind, count in (entry["move_accepts"] or {}).items():
            accepted[kind] += count
    scenario_weights = defaultdict(float)
    for entry in entries:
        for scenario, weight in entry["posterior_scenario_weights"].items():
            scenario_weights[scenario] += weight
    return {
        "episodes": len(entries),
        "not_identified_count": sum(entry["not_identified"] for entry in entries),
        "action_counts": {"sell": actions.count(-1), "flat": actions.count(0),
                          "buy": actions.count(1)},
        "mean_structural_ess": fmean(entry["structural_ess"] for entry in entries),
        "minimum_structural_ess": min(entry["minimum_structural_ess"] for entry in entries),
        "structural_ess_below_two_count": sum(entry["structural_ess"] < 2
                                              for entry in entries),
        "mean_maximum_structure_weight": fmean(
            entry["maximum_structure_weight"] for entry in entries),
        "mean_unique_structural_particles": fmean(
            entry["unique_structural_particles"] for entry in entries),
        "mean_particle_diversity": fmean(entry["particle_diversity"] for entry in entries),
        "resampling_count": sum(entry["resampling_count"] for entry in entries),
        "mean_posterior_scenario_weights": {
            scenario: weight / len(entries)
            for scenario, weight in sorted(scenario_weights.items())},
        "move_attempts": dict(sorted(attempted.items())),
        "move_accepts": dict(sorted(accepted.items())),
        "accepted_structure_changes": sum(entry["accepted_structure_changes"] or 0
                                          for entry in entries),
        "replay_transition_count": sum(entry["replay_transition_count"] or 0
                                       for entry in entries),
        "episodes_detail": entries,
    }


def summarize(rows, names, comparators, include_worst=False):
    if not rows:
        return {}
    out = {}
    for name in names:
        pnl = [row["pnl"][name] for row in rows]
        entry = {"mean_pnl": fmean(pnl), "sd_pnl": pstdev(pnl),
                 "trade_rate": fmean(row["actions"][name] != 0 for row in rows),
                 "hit_rate_when_trading": (
                     fmean(p > 0 for p, row in zip(pnl, rows) if row["actions"][name])
                     if any(row["actions"][name] for row in rows) else None),
                 "cvar_5pct": fmean(sorted(pnl)[:max(1, len(pnl) // 20)]),
                 "paired_minus": {}}
        if include_worst:
            worst = min(rows, key=lambda row: row["pnl"][name])
            entry["worst_episode"] = {"seed": worst["seed"], "pnl": worst["pnl"][name]}
        for other in comparators:
            if other == name:
                continue
            diff = [row["pnl"][name] - row["pnl"][other] for row in rows]
            low, high = paired_interval(diff)
            entry["paired_minus"][other] = {"mean": fmean(diff), "ci95": [low, high]}
        out[name] = entry
    return out


def summarize_scenarios(rows, names):
    by_scenario = defaultdict(list)
    for row in rows:
        by_scenario[row["scenario"]].append(row)
    return {
            scenario: {"n": len(group),
                       "mean_forward_return": fmean(r["forward_return"] for r in group),
                       "strategies": {n: {"mean_pnl": fmean(r["pnl"][n] for r in group),
                                          "trade_rate": fmean(r["actions"][n] != 0 for r in group)}
                                      for n in names}}
            for scenario, group in sorted(by_scenario.items())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--count", type=int, default=500)
    parser.add_argument("--oracle-rollouts", type=int, default=16)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--flexible-model", type=Path,
                        help="locally trained S5 model from train_mfsm_sim_flexible.py")
    parser.add_argument("--s4-config", type=Path,
                        help="selected S4 configuration from select_mfsm_sim_s4.py")
    parser.add_argument("--risk-control", action="store_true",
                        help="report buying only when S3, S5 or S4 would buy")
    parser.add_argument("--secondary-start", type=int, default=None,
                        help="first seed of the secondary slice of the same run")
    args = parser.parse_args()
    if args.count <= 0:
        parser.error("episode count must be positive")
    seeds = range(args.start, args.start + args.count)
    if seeds.start < DEV_SEEDS.start or seeds.stop > DEV_SEEDS.stop:
        raise SystemExit("only development seeds may be run before a protocol is frozen")
    if args.output and args.output.parent.exists():
        raise SystemExit("output directory already exists; choose a fresh development directory")
    secondary_start = args.secondary_start
    if secondary_start is not None and not seeds.start <= secondary_start < seeds.stop:
        raise SystemExit("secondary slice start must lie inside the reporting seeds")

    spec, priors = TradeSpec(), Priors()
    s4_config = None
    if args.s4_config:
        s4_config = load_s4_config(args.s4_config)
        s4_filter_config = validate_s4_config(s4_config, seeds, spec, priors)
    strategies = [Flat(), BuyDip(), SellDip(), FlowRule(),
                  OracleStrategy(args.oracle_rollouts)]
    if args.flexible_model:
        from mfsm_sim.learning import load_model

        model = load_model(args.flexible_model)
        validate_flexible_model(model, seeds, spec)
        strategies.append(FlexibleLearner(model))
    s4_trader = None
    if s4_config:
        s4_trader = MFSMTrader(s4_filter_config, priors)
        strategies.append(s4_trader)
    names = [s.name for s in strategies]
    rows, s4_diagnostics = [], {}
    for seed in seeds:
        row = run_paired_episode(seed, strategies, spec, priors)
        rows.append(row)
        if s4_trader is not None and row["triggered"]:
            s4_diagnostics[seed] = s4_trader.last_diagnostics
    if args.risk_control:
        selectors = ["S3_flow_rule"]
        if args.flexible_model:
            selectors.append("S5_flexible")
        if s4_config:
            selectors.append("S4_mfsm")
        names.extend(add_vetoed_strategies(rows, selectors))
    triggered = [row for row in rows if row["triggered"]]
    comparators = ["S0_flat", "S1_buy_dip", "S6_state_oracle"]
    if args.flexible_model or s4_config:
        comparators.append("S3_flow_rule")
    if args.flexible_model:
        comparators.append("S5_flexible")
    result = {
        "status": "development_diagnostic_synthetic_uncalibrated",
        "seeds": [seeds.start, seeds.stop],
        "trade_spec": spec.__dict__,
        "episodes": len(rows), "triggered": len(triggered),
        "all": summarize(triggered, names, comparators, include_worst=args.risk_control),
        "by_scenario": summarize_scenarios(triggered, names),
    }
    if args.flexible_model:
        result["flexible_model_sha256"] = hashlib.sha256(args.flexible_model.read_bytes()).hexdigest()
    if s4_config:
        result["s4_config_sha256"] = hashlib.sha256(args.s4_config.read_bytes()).hexdigest()
        result["s4_config"] = {
            "filter_config": asdict(s4_filter_config),
            "margin": s4_filter_config.margin,
            "selection_seed_range": s4_config["selection_seed_range"],
            "pilot_seed_range": s4_config["pilot_seed_range"],
            "chosen_configuration_index": s4_config.get("chosen_configuration_index"),
            "configuration_count": s4_config.get("configuration_count"),
            "source_sha256": s4_config["source_sha256"],
        }
        result["capture_ratio_s4_over_s6"] = capture_ratio(result["all"])
        result["s4_diagnostics"] = summarize_s4_diagnostics(s4_diagnostics)
    if secondary_start is not None:
        secondary_rows = [row for row in triggered if row["seed"] >= secondary_start]
        secondary = {
            "seed_start": secondary_start,
            "episodes": len(secondary_rows),
            "by_scenario": summarize_scenarios(secondary_rows, names),
            "all": summarize(secondary_rows, names, comparators, include_worst=args.risk_control),
        }
        if s4_config:
            secondary["capture_ratio_s4_over_s6"] = capture_ratio(secondary["all"])
            secondary["s4_diagnostics"] = summarize_s4_diagnostics(
                {seed: value for seed, value in s4_diagnostics.items()
                 if seed >= secondary_start})
        result["secondary"] = secondary
    text = json.dumps(result, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
