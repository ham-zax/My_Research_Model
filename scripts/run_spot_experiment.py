"""Extensible CLI runner for spot-only, long-only MFSM research experiments.

Runs strictly leak-free development experiments (fit -> disjoint conformal
calibration -> disjoint out-of-sample evaluation) with zero derivatives and
zero short selling. Supports preset worlds, custom JSON configs, and
paper-by-paper feature-group ablations.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
from random import Random
from statistics import fmean, pstdev

from mfsm_sim.spot_config import (
    SpotExecutionConfig,
    SpotExperimentConfig,
    SpotMarketConfig,
    VALID_MARKET_PRESETS,
    VALID_TRIGGER_MODES,
)
from mfsm_sim.spot_features import FEATURE_REGISTRY, extract_spot_features
from mfsm_sim.spot_harness import SpotStateOracle, SpotStrategy, run_spot_episode
from mfsm_sim.spot_models import (
    SpotBuyDip,
    SpotCash,
    SpotConformalKelly,
    SpotConformalVeto,
    SpotLiquidityRuleBouncer,
    SpotMetaVeto,
    collect_spot_rows,
    fit_spot_conformal_model,
)


class _TapeFeatureProbe(SpotStrategy):
    """Non-trading observer that records causal decision features per group."""

    name = "_probe"

    def __init__(self, groups: tuple[str, ...]):
        self.groups = groups
        self.last_by_group: dict[str, dict[str, float]] | None = None

    def decide_allocation(self, tape, cfg: SpotExecutionConfig) -> float:
        self.last_by_group = {
            g: FEATURE_REGISTRY[g](tape, cfg) for g in self.groups
        }
        return 0.0


def paired_bootstrap_ci(diffs: list[float], samples: int = 1000, seed: int = 0) -> list[float]:
    if not diffs:
        return [0.0, 0.0]
    rng = Random(seed)
    n = len(diffs)
    means = sorted(fmean(diffs[rng.randrange(n)] for _ in range(n)) for _ in range(samples))
    low = means[int(0.025 * samples)]
    high = means[max(0, int(0.975 * samples) - 1)]
    return [float(low), float(high)]


def summarize_spot_strategies(
    rows: list[dict],
    names: list[str],
    comparators: list[str],
    bootstrap_samples: int = 1000,
) -> dict:
    if not rows:
        return {}
    summary: dict = {}
    for name in names:
        pnls = [r["pnl"][name] for r in rows]
        allocs = [r["allocations"][name] for r in rows]
        traded = [p for p, a in zip(pnls, allocs) if a > 0.0]
        worst = min(rows, key=lambda r: r["pnl"][name])
        cvar5 = fmean(sorted(pnls)[:max(1, len(pnls) // 20)])
        mean_pnl = fmean(pnls)
        sd_pnl = pstdev(pnls) if len(pnls) > 1 else 0.0
        entry = {
            "mean_pnl": mean_pnl,
            "sd_pnl": sd_pnl,
            "mean_pnl_per_unit_deployed": (
                sum(pnls) / sum(allocs) if sum(allocs) > 1e-12 else 0.0
            ),
            "trade_rate": len(traded) / len(rows),
            "avg_allocation": fmean(allocs),
            "hit_rate_when_trading": fmean(p > 0.0 for p in traded) if traded else None,
            "cvar_5pct": cvar5,
            "profit_to_cvar5": (mean_pnl / abs(cvar5)) if cvar5 < -1e-9 else None,
            "worst_episode": {"seed": worst["seed"], "pnl": worst["pnl"][name]},
            "paired_minus": {},
        }
        for other in comparators:
            if other == name or other not in names:
                continue
            diffs = [r["pnl"][name] - r["pnl"][other] for r in rows]
            entry["paired_minus"][other] = {
                "mean": fmean(diffs),
                "ci95": paired_bootstrap_ci(diffs, samples=bootstrap_samples),
            }
        summary[name] = entry
    return summary


def summarize_by_scenario(rows: list[dict], names: list[str]) -> dict:
    groups = defaultdict(list)
    for r in rows:
        groups[r["scenario"]].append(r)
    out = {}
    for sc, sc_rows in sorted(groups.items()):
        out[sc] = {
            "n": len(sc_rows),
            "mean_forward_return": fmean(r["forward_return"] for r in sc_rows),
            "strategies": {
                name: {
                    "mean_pnl": fmean(r["pnl"][name] for r in sc_rows),
                    "trade_rate": fmean(r["allocations"][name] > 0.0 for r in sc_rows),
                    "avg_allocation": fmean(r["allocations"][name] for r in sc_rows),
                }
                for name in names
            },
        }
    return out


def run_experiment(config: SpotExperimentConfig, include_ablation: bool = False) -> dict:
    priors = config.market.build_priors()
    exec_cfg = config.execution

    fit_seeds = range(config.fit_seeds[0], config.fit_seeds[1])
    cal_seeds = range(config.calibration_seeds[0], config.calibration_seeds[1])
    eval_seeds = range(config.eval_seeds[0], config.eval_seeds[1])

    all_groups = config.feature_groups
    fit_rows = collect_spot_rows(fit_seeds, exec_cfg, priors, all_groups)
    cal_rows = collect_spot_rows(cal_seeds, exec_cfg, priors, all_groups)

    full_model = fit_spot_conformal_model(
        fit_rows, cal_rows, feature_groups=all_groups, conformal_alpha=config.conformal_alpha
    )

    probe = _TapeFeatureProbe(all_groups)
    strategies = [
        SpotCash(),
        SpotBuyDip(),
        SpotLiquidityRuleBouncer(),
        SpotMetaVeto(full_model, margin=0.5, name="spot_meta_veto"),
        SpotConformalVeto(
            full_model, mean_margin=0.5, downside_floor=-1.0, name="spot_conformal_veto"
        ),
        SpotConformalKelly(
            full_model,
            mean_margin=0.5,
            downside_floor=-3.0,
            kelly_scale=0.85,
            name="spot_conformal_kelly",
        ),
        SpotStateOracle(rollouts=config.oracle_rollouts),
    ]
    names = [s.name for s in strategies]

    triggered = []
    eval_features_by_group: list[dict[str, dict[str, float]]] = []
    eval_cov_hits, eval_down_hits = [], []
    for seed in eval_seeds:
        probe.last_by_group = None
        row = run_spot_episode(seed, [*strategies, probe], exec_cfg, priors)
        if not row["triggered"]:
            continue
        # Remove internal observer from reported strategy dicts.
        row["allocations"].pop(probe.name, None)
        row["pnl"].pop(probe.name, None)
        row["max_adverse"].pop(probe.name, None)
        triggered.append(row)
        eval_features_by_group.append(probe.last_by_group)
        flat_feats = {k: v for g in all_groups for k, v in probe.last_by_group[g].items()}
        pred = full_model.predict_bundle(flat_feats)
        y = row["pnl"]["spot_buy_dip"]
        eval_cov_hits.append(pred["interval_low"] <= y <= pred["interval_high"])
        eval_down_hits.append(pred["downside_bound"] <= y)

    result = {
        "status": "spot_only_development_diagnostic_uncalibrated",
        "config": config.to_dict(),
        "counts": {
            "fit_episodes": len(fit_seeds),
            "fit_triggered": len(fit_rows),
            "calibration_episodes": len(cal_seeds),
            "calibration_triggered": len(cal_rows),
            "eval_episodes": len(eval_seeds),
            "eval_triggered": len(triggered),
        },
        "conformal_calibration": {
            "alpha": full_model.conformal_alpha,
            "target_coverage": 1.0 - full_model.conformal_alpha,
            "empirical_cal_coverage": full_model.calibration_coverage,
            "empirical_cal_downside_coverage": full_model.calibration_downside_coverage,
            "empirical_eval_coverage": fmean(eval_cov_hits) if eval_cov_hits else None,
            "empirical_eval_downside_coverage": fmean(eval_down_hits) if eval_down_hits else None,
            "mean_interval_width": full_model.calibration_mean_width,
            "interval_correction": full_model.interval_correction,
            "downside_correction": full_model.downside_correction,
            "feature_count": len(full_model.feature_names),
            "feature_names": list(full_model.feature_names),
        },
        "all": summarize_spot_strategies(
            triggered,
            names,
            comparators=["spot_cash", "spot_buy_dip", "spot_meta_veto", "spot_oracle_long_only"],
            bootstrap_samples=config.bootstrap_samples,
        ),
        "by_scenario": summarize_by_scenario(triggered, names),
    }

    if include_ablation and eval_features_by_group:
        # Derive exact per-group keys dynamically from the live extractor outputs.
        group_to_keys = {
            g: tuple(eval_features_by_group[0][g].keys()) for g in all_groups
        }
        ablation_sets = [
            ("core_tape_only", ("core_tape",)),
            ("core_plus_illusion_of_liquidity", ("core_tape", "illusion_of_liquidity")),
            ("core_plus_risk_absorption", ("core_tape", "risk_absorption")),
            ("core_plus_liquidity_recovery", ("core_tape", "liquidity_recovery")),
            ("core_plus_residual_stress", ("core_tape", "residual_stress")),
            ("all_2026_papers_combined", all_groups),
        ]
        ablation_out = {}
        for label, grp in ablation_sets:
            if any(g not in group_to_keys for g in grp):
                continue
            keys = tuple(k for g in grp for k in group_to_keys[g])
            sub_fit = [
                {**r, "features": {k: r["features"][k] for k in keys}}
                for r in fit_rows
            ]
            sub_cal = [
                {**r, "features": {k: r["features"][k] for k in keys}}
                for r in cal_rows
            ]
            sub_model = fit_spot_conformal_model(
                sub_fit, sub_cal, feature_groups=grp, conformal_alpha=config.conformal_alpha
            )
            # Binary {0.0, 1.0} decisions reuse exact SpotBuyDip paired P&L (0.0 when cash).
            meta_pnls, meta_allocs = [], []
            conf_pnls, conf_allocs = [], []
            cov_hits, down_hits = [], []
            for row, by_group in zip(triggered, eval_features_by_group):
                sub_f = {k: by_group[g][k] for g in grp for k in group_to_keys[g]}
                pred = sub_model.predict_bundle(sub_f)
                y = row["pnl"]["spot_buy_dip"]
                cov_hits.append(pred["interval_low"] <= y <= pred["interval_high"])
                down_hits.append(pred["downside_bound"] <= y)

                m_buy = pred["mean_pnl"] > 0.5
                meta_allocs.append(1.0 if m_buy else 0.0)
                meta_pnls.append(y if m_buy else 0.0)

                c_buy = pred["mean_pnl"] > 0.5 and pred["downside_bound"] >= -1.0
                conf_allocs.append(1.0 if c_buy else 0.0)
                conf_pnls.append(y if c_buy else 0.0)

            ablation_out[label] = {
                "groups": list(grp),
                "feature_count": len(keys),
                "eval_conformal_coverage": fmean(cov_hits),
                "eval_downside_coverage": fmean(down_hits),
                "mean_interval_width": sub_model.calibration_mean_width,
                "meta_veto_mean_pnl": fmean(meta_pnls),
                "meta_veto_cvar5": fmean(sorted(meta_pnls)[:max(1, len(meta_pnls) // 20)]),
                "meta_veto_trade_rate": fmean(a > 0.0 for a in meta_allocs),
                "conformal_veto_mean_pnl": fmean(conf_pnls),
                "conformal_veto_cvar5": fmean(sorted(conf_pnls)[:max(1, len(conf_pnls) // 20)]),
                "conformal_veto_trade_rate": fmean(a > 0.0 for a in conf_allocs),
            }
        result["paper_feature_ablation"] = ablation_out
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="optional JSON SpotExperimentConfig file")
    parser.add_argument("--preset", choices=VALID_MARKET_PRESETS, default="mfsm_default")
    parser.add_argument("--trigger-mode", choices=VALID_TRIGGER_MODES, default="fixed_return")
    parser.add_argument("--horizon", type=int, default=30)
    parser.add_argument("--fee-bps", type=float, default=5.0)
    parser.add_argument("--stop-loss-pct", type=float, default=None)
    parser.add_argument("--take-profit-pct", type=float, default=None)
    parser.add_argument("--fit-count", type=int, default=3000)
    parser.add_argument("--cal-count", type=int, default=2000)
    parser.add_argument("--eval-count", type=int, default=1000)
    parser.add_argument("--conformal-alpha", type=float, default=0.25)
    parser.add_argument("--ablation", action="store_true", help="run paper-by-paper feature ablation")
    parser.add_argument("--output", type=Path, help="fresh output JSON path")
    args = parser.parse_args()

    if args.output and args.output.parent.exists():
        raise SystemExit("output directory already exists; choose a fresh directory")

    if args.config:
        config = SpotExperimentConfig.from_json(args.config)
    else:
        config = SpotExperimentConfig(
            name=f"spot_{args.preset}_{args.trigger_mode}",
            market=SpotMarketConfig(preset=args.preset),
            execution=SpotExecutionConfig(
                trigger_mode=args.trigger_mode,
                horizon=args.horizon,
                fee_bps=args.fee_bps,
                stop_loss_pct=args.stop_loss_pct,
                take_profit_pct=args.take_profit_pct,
            ),
            fit_seeds=(10_000, 10_000 + args.fit_count),
            calibration_seeds=(20_000, 20_000 + args.cal_count),
            eval_seeds=(0, args.eval_count),
            conformal_alpha=args.conformal_alpha,
        )

    result = run_experiment(config, include_ablation=args.ablation)
    text = json.dumps(result, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
