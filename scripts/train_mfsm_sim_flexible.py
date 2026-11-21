"""Train S5 on development seeds; results are synthetic development diagnostics."""

import argparse
from dataclasses import replace
from itertools import product
import json
from pathlib import Path
from statistics import fmean

from mfsm_sim.harness import TradeSpec
from mfsm_sim.learning import (
    collect_training_rows, fit, normalize_config, save_model, select_action,
    validate_development_seeds,
)


CONFIGURATIONS = tuple(
    normalize_config({"max_leaf_nodes": leaves, "l2_regularization": l2,
                      "no_trade_margin": margin})
    for leaves, l2, margin in product((8, 16, 31), (1.0, 10.0), (0.0, 0.5))
)


def validation_diagnostics(rows, predictions, margin, episodes):
    """Use realized accounting labels, including zeros from flat decisions."""
    if not rows or len(rows) != len(predictions):
        raise ValueError("validation needs triggered rows and matching predictions")
    actions = [select_action(buy, sell, margin) for buy, sell in predictions]
    pnl = [row["buy_pnl"] if action == 1 else row["sell_pnl"] if action == -1 else 0.0
           for row, action in zip(rows, actions)]
    traded = [value for value, action in zip(pnl, actions) if action]
    return {
        "mean_pnl": fmean(pnl),
        "mean_pnl_all_episodes": sum(pnl) / episodes,
        "trade_rate": len(traded) / len(rows),
        "hit_rate_when_trading": fmean(value > 0 for value in traded) if traded else None,
        "cvar_5pct": fmean(sorted(pnl)[:max(1, len(pnl) // 20)]),
        "worst_pnl": min(pnl),
        "action_counts": {"flat": actions.count(0), "buy": actions.count(1),
                          "sell": actions.count(-1)},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new output directory")
    parser.add_argument("--fit-start", type=int, default=10_000)
    parser.add_argument("--fit-count", type=int, default=5_000)
    parser.add_argument("--validation-start", type=int, default=15_000)
    parser.add_argument("--validation-count", type=int, default=5_000)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("--output must be a new directory; refusing to overwrite existing output")
    if args.fit_count <= 0 or args.validation_count <= 0:
        parser.error("fit and validation counts must be positive")
    fit_seeds = range(args.fit_start, args.fit_start + args.fit_count)
    validation_seeds = range(args.validation_start, args.validation_start + args.validation_count)
    try:
        validate_development_seeds(fit_seeds)
        validate_development_seeds(validation_seeds)
    except ValueError as exc:
        parser.error(str(exc))
    if max(fit_seeds.start, validation_seeds.start) < min(fit_seeds.stop, validation_seeds.stop):
        parser.error("fit and validation seed ranges must not overlap")

    spec = TradeSpec()
    train_rows = collect_training_rows(fit_seeds, spec)
    validation_rows = collect_training_rows(validation_seeds, spec)
    if not train_rows or not validation_rows:
        parser.error("fit and validation ranges must both include triggered episodes")
    cached = {}
    trials = []
    best_model = None
    best_mean = float("-inf")
    for index, config in enumerate(CONFIGURATIONS):
        key = (config["max_leaf_nodes"], config["l2_regularization"])
        if key not in cached:
            model = fit(train_rows, config)
            predictions = model.predict_pnls_many(row["features"] for row in validation_rows)
            cached[key] = model, predictions
        model, predictions = cached[key]
        diagnostics = validation_diagnostics(validation_rows, predictions,
                                             config["no_trade_margin"], len(validation_seeds))
        trials.append({"configuration_index": index, "config": config,
                       "validation": diagnostics})
        # Strict improvement preserves declared configuration order on ties.
        if diagnostics["mean_pnl"] > best_mean:
            best_mean = diagnostics["mean_pnl"]
            best_model = replace(model, margin=config["no_trade_margin"])
            chosen_index = index

    best_model = replace(best_model,
                         fit_seed_range=(fit_seeds.start, fit_seeds.stop),
                         selection_seed_range=(validation_seeds.start, validation_seeds.stop),
                         trade_spec=spec)
    report = {
        "status": "development_diagnostic_synthetic_uncalibrated",
        "seed_ranges_half_open": {"fit": [fit_seeds.start, fit_seeds.stop],
                                  "validation": [validation_seeds.start, validation_seeds.stop]},
        "episodes": {"fit": len(fit_seeds), "validation": len(validation_seeds)},
        "triggered": {"fit": len(train_rows), "validation": len(validation_rows)},
        "trade_spec": spec.__dict__,
        "feature_names": list(best_model.feature_names),
        "configuration_count": len(CONFIGURATIONS),
        "model_pair_fit_count": len(cached),
        "selection_metric": "mean realized validation P&L per triggered episode, flat included",
        "tie_break": "first declared configuration; actions flat then buy then sell",
        "configurations": trials,
        "chosen_configuration_index": chosen_index,
        "chosen_config": trials[chosen_index]["config"],
        "chosen_validation": trials[chosen_index]["validation"],
        "model_file": "model.pkl",
    }
    # mkdir is exclusive even if another process created the path during fitting.
    args.output.mkdir(parents=True, exist_ok=False)
    save_model(best_model, args.output / "model.pkl")
    report_text = json.dumps(report, indent=2, sort_keys=True, allow_nan=False)
    (args.output / "training_report.json").write_text(report_text + "\n", encoding="utf-8")
    print(report_text)


if __name__ == "__main__":
    main()
