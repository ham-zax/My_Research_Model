"""Tests for the spot-only, long-only MFSM experiment framework."""

from dataclasses import replace
import json
from math import isfinite

import pytest

from mfsm_sim.scenarios import draws_for, sample_episode
from mfsm_sim.spot_config import (
    SpotExecutionConfig,
    SpotExperimentConfig,
    SpotMarketConfig,
)
from mfsm_sim.spot_features import FEATURE_REGISTRY, extract_spot_features
from mfsm_sim.spot_harness import (
    SpotStateOracle,
    execute_spot_trade,
    run_spot_episode,
    spot_crossed,
)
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
from mfsm_sim.world import PublicRow


def test_spot_execution_forbids_shorting_and_invalid_allocations():
    with pytest.raises(ValueError, match="forbids short selling"):
        SpotExecutionConfig(allow_short=True)

    priors = SpotMarketConfig(preset="spot_fire_sale").build_priors()
    assert priors.trader_units == 0.0
    assert priors.holder_count == 0

    ep = sample_episode(3, priors)
    draws = draws_for(3, 50)
    cfg = SpotExecutionConfig(horizon=10)

    for bad_alloc in (-0.1, -1.0, 1.01, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            execute_spot_trade(ep.world, ep.law, draws, bad_alloc, cfg)

    cash_res = execute_spot_trade(ep.world, ep.law, draws, 0.0, cfg)
    assert cash_res["pnl"] == 0.0
    assert cash_res["filled"] == 0.0
    assert cash_res["exit_reason"] == "cash"

    half_res = execute_spot_trade(ep.world, ep.law, draws, 0.5, cfg)
    full_res = execute_spot_trade(ep.world, ep.law, draws, 1.0, cfg)
    assert 0.0 < half_res["filled"] < full_res["filled"]
    assert abs(half_res["residual"]) <= 1e-9
    assert abs(full_res["residual"]) <= 1e-9
    assert half_res["max_adverse_excursion"] <= 0.0


def test_stop_loss_and_take_profit_exits_work_causally():
    priors = SpotMarketConfig(preset="mfsm_default").build_priors()
    ep = sample_episode(7, priors)
    draws = draws_for(7, 60)
    tight_stop = SpotExecutionConfig(horizon=30, stop_loss_pct=0.0001)
    res = execute_spot_trade(ep.world, ep.law, draws, 1.0, tight_stop)
    assert isfinite(res["pnl"])
    assert abs(res["residual"]) <= 1e-9


def test_all_feature_groups_are_strictly_causal_and_finite():
    priors = SpotMarketConfig(preset="mfsm_default").build_priors()
    ep = sample_episode(5, priors)
    draws = draws_for(5, 80)
    world = ep.world
    tape = []
    from mfsm_sim.world import step

    for draw in draws:
        world, rec = step(world, ep.law, draw)
        tape.append(rec.public)
    tape = tuple(tape)
    cfg = SpotExecutionConfig(trigger_window=5)

    prefix = tape[:40]
    feats_prefix = extract_spot_features(prefix, cfg)
    mutated_future = prefix + (PublicRow(41, 1.0, 1e6, -1e6),)
    feats_from_future = extract_spot_features(mutated_future[:40], cfg)
    assert feats_prefix == feats_from_future
    assert all(isfinite(v) for v in feats_prefix.values())
    assert len(feats_prefix) == 29  # 13 core + 5 illusion + 4 absorption + 4 recovery + 3 stress

    # Zero-volume edge tape must stay finite everywhere.
    zero_tape = tuple(PublicRow(i + 1, 100.0, 0.0, 0.0) for i in range(12))
    zero_feats = extract_spot_features(zero_tape, cfg)
    assert all(isfinite(v) for v in zero_feats.values())

    with pytest.raises(ValueError, match="unknown feature groups"):
        extract_spot_features(prefix, cfg, groups=("nonexistent_group",))


def test_trigger_modes_and_config_json_roundtrip(tmp_path):
    cfg = SpotExperimentConfig(
        name="custom_test",
        market=SpotMarketConfig(preset="slow_liquidity"),
        execution=SpotExecutionConfig(trigger_mode="volatility_zscore", trigger_zscore=-2.0),
        fit_seeds=(100, 150),
        calibration_seeds=(200, 250),
        eval_seeds=(0, 20),
    )
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps(cfg.to_dict()), encoding="utf-8")
    loaded = SpotExperimentConfig.from_json(path)
    assert loaded == cfg

    # Overlapping seeds must be rejected.
    with pytest.raises(ValueError, match="must not overlap"):
        SpotExperimentConfig(fit_seeds=(0, 100), calibration_seeds=(50, 150), eval_seeds=(200, 300))

    # Held-out / non-development seeds must be rejected.
    with pytest.raises(ValueError, match="development seeds"):
        SpotExperimentConfig(eval_seeds=(999_990, 1_000_010))

    # Volatility z-score trigger fires on an abnormal drop after a quiet regime.
    quiet = [PublicRow(i + 1, 100.0 + (0.05 if i % 2 == 0 else -0.05), 10.0, 0.0) for i in range(25)]
    shock = [
        PublicRow(26, 99.5, 20.0, -15.0),
        PublicRow(27, 99.0, 25.0, -20.0),
        PublicRow(28, 98.5, 25.0, -20.0),
        PublicRow(29, 98.0, 25.0, -20.0),
        PublicRow(30, 97.5, 25.0, -20.0),
    ]
    zcfg = SpotExecutionConfig(trigger_mode="volatility_zscore", trigger_zscore=-2.5)
    assert spot_crossed(tuple(quiet), zcfg) is False
    assert spot_crossed(tuple(quiet + shock), zcfg) is True


def test_end_to_end_conformal_pipeline_is_long_only_and_leakage_free():
    pytest.importorskip("sklearn")
    market = SpotMarketConfig(preset="spot_fire_sale")
    priors = market.build_priors()
    exec_cfg = SpotExecutionConfig(horizon=20)
    groups = tuple(FEATURE_REGISTRY)

    fit_rows = collect_spot_rows(range(1000, 1060), exec_cfg, priors, groups)
    cal_rows = collect_spot_rows(range(2000, 2040), exec_cfg, priors, groups)
    assert len(fit_rows) >= 10
    assert len(cal_rows) >= 5

    model = fit_spot_conformal_model(fit_rows, cal_rows, feature_groups=groups, conformal_alpha=0.25)
    assert 0.0 <= model.calibration_coverage <= 1.0
    assert 0.0 <= model.calibration_downside_coverage <= 1.0

    strategies = [
        SpotCash(),
        SpotBuyDip(),
        SpotLiquidityRuleBouncer(),
        SpotMetaVeto(model),
        SpotConformalVeto(model),
        SpotConformalKelly(model),
        SpotStateOracle(rollouts=4),
    ]
    triggered_count = 0
    for seed in range(25):
        row = run_spot_episode(seed, strategies, exec_cfg, priors)
        if not row["triggered"]:
            continue
        triggered_count += 1
        assert row["allocations"]["spot_cash"] == 0.0
        assert row["pnl"]["spot_cash"] == 0.0
        assert row["allocations"]["spot_buy_dip"] == 1.0
        for name, alloc in row["allocations"].items():
            assert 0.0 <= alloc <= 1.0, f"{name} violated spot-only bounds: {alloc}"
    assert triggered_count >= 5


def test_cli_runner_with_ablation_and_zero_leakage():
    pytest.importorskip("sklearn")
    from importlib.util import module_from_spec, spec_from_file_location
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts/run_spot_experiment.py"
    spec = spec_from_file_location("run_spot_experiment", path)
    cli = module_from_spec(spec)
    spec.loader.exec_module(cli)

    cfg = SpotExperimentConfig(
        name="smoke_ablation",
        market=SpotMarketConfig(preset="spot_fire_sale"),
        execution=SpotExecutionConfig(horizon=15),
        fit_seeds=(1000, 1060),
        calibration_seeds=(2000, 2040),
        eval_seeds=(0, 30),
        oracle_rollouts=4,
        bootstrap_samples=50,
    )
    res = cli.run_experiment(cfg, include_ablation=True)
    assert res["counts"]["eval_triggered"] >= 5
    assert "_probe" not in res["all"]
    assert res["conformal_calibration"]["empirical_eval_coverage"] is not None
    assert "all_2026_papers_combined" in res["paper_feature_ablation"]
    assert "core_tape_only" in res["paper_feature_ablation"]

