from dataclasses import FrozenInstanceError, replace
from importlib.util import module_from_spec, spec_from_file_location
import inspect
import json
from math import fsum, isfinite
from pathlib import Path
from random import Random
import sys

import pytest

pytest.importorskip("numpy")

from mfsm_sim import filter as particle_filter
from mfsm_sim.filter import (
    FilterConfig, MFSMTrader, Particle, ParticleFilter, effective_sample_size,
    normalize_log_weights, systematic_resample,
)
from mfsm_sim.harness import TradeSpec, execute_trade, run_paired_episode
from mfsm_sim.scenarios import Priors, draws_for, sample_episode
from mfsm_sim.world import Draws, PublicRow, step


def concentrated_prior():
    return Priors(
        shock_tick=(3, 3), scenario_weights=(0.5, 0, 0.5, 0),
        holder_count=0, value_volatility=(0, 0), noise_scale=(0, 0),
        informed_share=(0, 0), impact=(0.001, 0.001),
        buyer_speed=(600, 600), buyer_delay=(1, 1), anchor_speed=(0.15, 0.15),
        dealer_cash=(40_000, 40_000), buyer_cash=(20_000, 20_000),
        news_size={"NEWS": (5, 5), "NEWS_CASCADE": (5, 5),
                   "LIQUIDITY": (0, 0), "NULL": (0, 0)},
        dump_units={"NEWS": (0, 0), "NEWS_CASCADE": (0, 0),
                    "LIQUIDITY": (40, 40), "NULL": (0, 0)},
    )


def public_tape(world, law, ticks):
    rows = []
    for _ in range(ticks):
        world, record = step(world, law, Draws())
        rows.append(record.public)
    return tuple(rows)


def ambiguous_candidates():
    episode = sample_episode(0, concentrated_prior())
    # The shock hasn't happened: both structures publish the same quiet tape.
    world = replace(episode.world, dumper=replace(episode.world.dumper, units=40))
    news = Particle("NEWS", replace(episode.law, news_size=5, dump_units=0), world, 0)
    liquidity = Particle("LIQUIDITY", replace(episode.law, news_size=0, dump_units=40), world, 1)
    return news, liquidity


@pytest.mark.parametrize("informed_share", [0.0, 0.8])
def test_noise_free_declared_prior_identifies_true_scenario(informed_share):
    priors = replace(concentrated_prior(), informed_share=(informed_share, informed_share),
                     informed_speed=(500, 500))
    episode = next(sample_episode(seed, priors) for seed in range(20)
                   if sample_episode(seed, priors).scenario == "NEWS")
    tape = public_tape(episode.world, episode.law, 10)
    trader = MFSMTrader(FilterConfig(method="nested", n_particles=24, rollouts=1, seed=17), priors)
    trader.decide(tape, TradeSpec(horizon=5, unwind_slack=2))
    assert trader.last_diagnostics["posterior_scenario_weights"]["NEWS"] >= 0.8
    assert all(isfinite(value) for value in (
        trader.last_diagnostics["buy_expected_pnl"],
        trader.last_diagnostics["sell_expected_pnl"],
    ))


def test_identical_tapes_remain_split_when_hidden_actions_disagree():
    candidates = ambiguous_candidates()
    tape = public_tape(candidates[0].world, candidates[0].law, 3)
    assert tape == public_tape(candidates[1].world, candidates[1].law, 3)
    spec = TradeSpec(horizon=15, unwind_slack=10)
    directions = []
    for candidate in candidates:
        world = candidate.world
        for _ in tape:
            world, _ = step(world, candidate.law, Draws())
        results = [execute_trade(world, candidate.law, (Draws(),) * 25, action, spec)["pnl"]
                   for action in (1, -1)]
        assert max(results) > 0
        directions.append(1 if results[0] > results[1] else -1)
    assert directions == [-1, 1]
    trader = MFSMTrader(FilterConfig(method="nested", n_particles=2, rollouts=2),
                        particle_factory=lambda rng, priors, count: candidates)
    assert trader.decide(tape, spec) == 0
    diagnostics = trader.last_diagnostics
    assert diagnostics["posterior_scenario_weights"]["NEWS"] == pytest.approx(0.5)
    assert diagnostics["posterior_scenario_weights"]["LIQUIDITY"] == pytest.approx(0.5)
    assert diagnostics["p_buy_beats_sell"] == pytest.approx(0.5)
    assert diagnostics["not_identified"] is True
    assert diagnostics["resampling_count"] == 0


@pytest.mark.parametrize("scenario,margin,expected", [
    ("NEWS", 0, -1), ("LIQUIDITY", 0, 1),
    ("NEWS", 100, 0), ("LIQUIDITY", 100, 0),
])
def test_identified_direction_trades_only_above_margin(scenario, margin, expected):
    candidate = next(p for p in ambiguous_candidates() if p.scenario == scenario)
    trader = MFSMTrader(FilterConfig(method="nested", n_particles=2, rollouts=1, margin=margin),
                        particle_factory=lambda rng, priors, count: (candidate, candidate))
    assert trader.decide(public_tape(candidate.world, candidate.law, 3),
                         TradeSpec(horizon=15, unwind_slack=10)) == expected
    assert trader.last_diagnostics["not_identified"] is False
    assert trader.last_diagnostics["unique_structural_particles"] == 1


def test_concentrated_weights_do_not_remove_other_structures_or_inflate_structural_ess():
    news, liquidity = ambiguous_candidates()
    candidates = (news, replace(liquidity, ancestor=1),
                  replace(liquidity, ancestor=2), replace(liquidity, ancestor=3))
    posterior = ParticleFilter(
        FilterConfig(method="nested", n_particles=4, rollouts=1),
        particle_factory=lambda rng, priors, count: candidates,
    ).infer(public_tape(news.world, news.law, 8))
    assert fsum(posterior.weights) == pytest.approx(1)
    assert all(weight >= 0 and isfinite(weight) for weight in posterior.weights)
    assert posterior.resampling_count == 0  # deterministic inner states
    assert posterior.structural_ess == pytest.approx(1)
    assert posterior.maximum_structure_weight == pytest.approx(1)
    assert posterior.ess == pytest.approx(8)  # eight states of one weighted structure
    assert {particle.scenario for particle in posterior.particles} == {"NEWS", "LIQUIDITY"}
    assert len(posterior.particles) == 32


def test_structure_can_recover_after_normalized_mass_underflows(monkeypatch):
    candidates = ambiguous_candidates()
    original = particle_filter.step

    def deterministic(world, law, draws):
        world, record = original(world, law, Draws())
        # Exact finite posterior: NEWS publishes one unit, LIQUIDITY zero.
        return world, replace(record, public=PublicRow(world.tick, 100, float(law.news_size > 0), 0))

    monkeypatch.setattr(particle_filter, "step", deterministic)
    model = ParticleFilter(FilterConfig(method="nested", n_particles=2, state_particles=3, volume_band=0.02,
                                        backend="scalar"),
                           particle_factory=lambda rng, priors, count: candidates)
    tape = tuple(PublicRow(i + 1, 100, v, 0) for i, v in enumerate((0, 0, 1, 1)))
    prefix = model.infer(tape[:2])
    assert prefix.structure_weights == (0.0, 1.0)
    posterior = model.infer(tape)
    # Each structure has two matching and two mismatching rows: exact odds 1.
    assert posterior.structure_weights == pytest.approx((0.5, 0.5))
    assert posterior.structural_ess == pytest.approx(2)
    assert posterior.minimum_structural_ess == pytest.approx(1)
    assert posterior.resampling_count == 0
    assert {p.ancestor for p in posterior.particles} == {0, 1}


def test_unequal_prior_ambiguity_preserves_mass_and_action_probability():
    news, liquidity = ambiguous_candidates()
    candidates = (replace(news, prior_weight=0.8), replace(liquidity, prior_weight=0.2))
    trader = MFSMTrader(FilterConfig(method="nested", n_particles=2, rollouts=1),
                        particle_factory=lambda rng, priors, count: candidates)
    assert trader.decide(public_tape(news.world, news.law, 3),
                         TradeSpec(horizon=15, unwind_slack=10)) == -1
    diagnostics = trader.last_diagnostics
    assert diagnostics["posterior_scenario_weights"]["NEWS"] == pytest.approx(0.8)
    assert diagnostics["p_buy_beats_sell"] == pytest.approx(0.2)
    assert diagnostics["structural_ess"] == pytest.approx(1 / (0.8**2 + 0.2**2))


def test_scenario_stratification_is_corrected_back_to_declared_prior():
    priors = replace(Priors(), scenario_weights=(0.7, 0.1, 0.15, 0.05))
    posterior = ParticleFilter(FilterConfig(method="nested", n_particles=20, state_particles=2), priors).infer(())
    masses = {scenario: fsum(w for p, w in zip(posterior.particles, posterior.weights)
                            if p.scenario == scenario) for scenario in particle_filter.SCENARIOS}
    assert tuple(masses.values()) == pytest.approx(priors.scenario_weights)
    assert len({p.ancestor for p in posterior.particles}) == 20


def test_diversity_merges_news_controls_that_cannot_affect_any_trade():
    _news, liquidity = ambiguous_candidates()
    candidates = (replace(liquidity, law=replace(liquidity.law, informed_share=0.3,
                                                informed_speed=200)),
                  replace(liquidity, law=replace(liquidity.law, informed_share=0.9,
                                                informed_speed=800), ancestor=2))
    posterior = ParticleFilter(FilterConfig(method="nested", n_particles=2),
                               particle_factory=lambda *args: candidates).infer(())
    assert posterior.structural_ess == pytest.approx(1)
    assert len({p.structure_key for p in posterior.particles}) == 1
    # Actual simulation laws remain intact; only the diversity key is grouped.
    assert {p.law.informed_share for p in posterior.particles} == {0.3, 0.9}


def test_diversity_retains_informed_share_uncertainty_before_scheduled_news():
    news, _liquidity = ambiguous_candidates()
    candidates = (replace(news, law=replace(news.law, informed_share=0.3)),
                  replace(news, law=replace(news.law, informed_share=0.9), ancestor=2))
    posterior = ParticleFilter(FilterConfig(method="nested", n_particles=2),
                               particle_factory=lambda *args: candidates).infer(())
    assert posterior.structural_ess == pytest.approx(2)


def test_resampling_is_confined_to_each_structure():
    news, liquidity = ambiguous_candidates()
    candidates = tuple(replace(p, law=replace(p.law, noise_scale=1, shock_tick=100))
                       for p in (news, liquidity))
    posterior = ParticleFilter(
        FilterConfig(method="nested", n_particles=2, state_particles=8, volume_band=0.001,
                     signed_volume_band=0.001),
        particle_factory=lambda rng, priors, count: candidates,
    ).infer((PublicRow(1, 100, 0, 0), PublicRow(2, 100, 0, 0)))
    assert posterior.resampling_count > 0
    assert [sum(p.ancestor == i for p in posterior.particles) for i in (0, 1)] == [8, 8]
    assert fsum(posterior.weights) == pytest.approx(1)


def test_log_weight_normalization_is_stable_for_tiny_likelihoods():
    weights = normalize_log_weights((-100_000, -100_001, -1_000_000))
    assert fsum(weights) == pytest.approx(1)
    assert weights[0] > weights[1] > weights[2] == 0
    assert 1 <= effective_sample_size(weights) <= 3
    with pytest.raises(ValueError, match="nonfinite"):
        normalize_log_weights((float("-inf"), float("-inf")))


def test_resampled_clones_have_no_shared_mutable_rng_and_diverge_with_fresh_noise():
    news, liquidity = ambiguous_candidates()
    noisy = replace(news, law=replace(news.law, noise_scale=1.0, shock_tick=100))
    clones = systematic_resample((noisy, liquidity), (1.0, 0.0), Random(4))
    assert clones == (noisy, noisy)
    assert "rng" not in Particle.__dataclass_fields__
    with pytest.raises(FrozenInstanceError):
        clones[0].ancestor = 10
    posterior = ParticleFilter(FilterConfig(method="nested", n_particles=2, rollouts=1),
                               particle_factory=lambda rng, priors, count: clones).infer(
                                   (PublicRow(1, 100, 0, 0),))
    assert posterior.particles[0].world != posterior.particles[1].world
    assert noisy.world.tick == 0


def test_public_harness_isolation_and_reinitialization_are_deterministic(monkeypatch):
    actual_seed = 424_242
    episode = sample_episode(actual_seed)
    generated = []
    original = particle_filter.sample_episode

    def own_sample(seed, priors):
        candidate = original(seed, priors)
        generated.append((seed, candidate.world))
        return candidate

    monkeypatch.setattr(particle_filter, "sample_episode", own_sample)
    trader = MFSMTrader(FilterConfig(method="nested", n_particles=4, rollouts=1, seed=7))
    seen = []
    decide = trader.decide

    def observe(tape, spec):
        assert all(type(row) is PublicRow for row in tape)
        seen.append(tape)
        return decide(tape, spec)

    monkeypatch.setattr(trader, "decide", observe)
    spec = TradeSpec(trigger_return=1, horizon=3, unwind_slack=2)
    first = run_paired_episode(actual_seed, [trader], spec, episode=episode)
    first_diagnostics = trader.last_diagnostics.copy()
    second = run_paired_episode(actual_seed, [trader], spec, episode=episode)
    assert first["triggered"] and second["triggered"]
    assert first["actions"] == second["actions"] and first["pnl"] == second["pnl"]
    assert trader.last_diagnostics == first_diagnostics
    assert seen[0] == seen[1]
    assert len(generated) == 8
    assert [seed for seed, _ in generated[:4]] == [seed for seed, _ in generated[4:]]
    assert all(0 <= seed < 1_000_000 and world is not episode.world
               for seed, world in generated)
    assert trader.uses_hidden_state is False
    assert tuple(inspect.signature(MFSMTrader.decide).parameters) == ("self", "tape", "spec")


def test_paired_future_noise_is_common_within_actions_only(monkeypatch):
    candidates = ambiguous_candidates()
    calls = []
    original = particle_filter.execute_trade

    def record(world, law, draws, action, spec):
        calls.append((draws, action))
        return original(world, law, draws, action, spec)

    monkeypatch.setattr(particle_filter, "execute_trade", record)
    trader = MFSMTrader(FilterConfig(method="nested", n_particles=2, state_particles=1, rollouts=2,
                                    backend="scalar"),
                        particle_factory=lambda rng, priors, count: candidates)
    trader.decide(public_tape(candidates[0].world, candidates[0].law, 3),
                  TradeSpec(horizon=3, unwind_slack=0))
    assert len(calls) == 8
    for index in range(0, len(calls), 2):
        assert calls[index][0] is calls[index + 1][0]
        assert (calls[index][1], calls[index + 1][1]) == (1, -1)
        assert len(calls[index][0]) >= 4
    assert len({draws for draws, action in calls if action == 1}) == 4


def test_numpy_nested_inference_and_valuation_match_scalar_with_same_draws():
    episode = sample_episode(7)
    world, rows = episode.world, []
    for draw in draws_for(7, 20):
        world, record = step(world, episode.law, draw)
        rows.append(record.public)
    config = FilterConfig(method="nested", n_particles=8, state_particles=4, rollouts=2,
                          backend="scalar", seed=19)
    scalar, vector = MFSMTrader(config), MFSMTrader(replace(config, backend="numpy"))
    tape, spec = tuple(rows), TradeSpec(horizon=5, unwind_slack=3)
    assert scalar.decide(tape, spec) == vector.decide(tape, spec)
    for key in ("structural_ess", "buy_expected_pnl", "sell_expected_pnl", "p_buy_beats_sell"):
        assert scalar.last_diagnostics[key] == pytest.approx(vector.last_diagnostics[key], abs=1e-8)
    left, right = scalar.filter.infer(tape), vector.filter.infer(tape)
    assert left.weights == pytest.approx(right.weights, abs=1e-8)
    for a, b in zip(left.particles, right.particles):
        assert a.law == b.law and a.ancestor == b.ancestor
        assert a.world.tick == b.world.tick
        assert a.world.value == pytest.approx(b.world.value, abs=1e-10)
        assert a.world.signals == pytest.approx(b.world.signals, abs=1e-10)
        for account in ("dealer", "buyer", "noise", "dumper", "trader", "informed"):
            aa, bb = getattr(a.world, account), getattr(b.world, account)
            assert (aa.cash, aa.units) == pytest.approx((bb.cash, bb.units), abs=2e-8)
        for aa, bb in zip(a.world.holders, b.world.holders):
            assert (aa.mode, aa.breach_ticks) == (bb.mode, bb.breach_ticks)
            assert (aa.account.cash, aa.account.units) == pytest.approx(
                (bb.account.cash, bb.account.units), abs=2e-8)


@pytest.mark.parametrize("changes", [
    {"n_particles": 0}, {"rollouts": True}, {"state_particles": 0}, {"mark_band": 0},
    {"volume_band": float("nan")}, {"margin": -1},
    {"disagreement_bounds": (0.7, 0.3)}, {"seed": 1.5}, {"backend": "unrecognized"},
    {"move_interval": 0}, {"move_steps": 0}, {"proposal_scale": float("nan")},
    {"auxiliary_refresh": 1.1},
])
def test_invalid_config_is_rejected(changes):
    with pytest.raises(ValueError):
        FilterConfig(method="nested", **changes)


@pytest.mark.parametrize("tape,error", [
    ((PublicRow(2, 100, 0, 0),), ValueError),
    ((PublicRow(1, 0, 0, 0),), ValueError),
    ((PublicRow(1, 100, float("nan"), 0),), ValueError),
    ((sample_episode(0).world,), TypeError),
])
def test_filter_rejects_incomplete_or_nonpublic_tapes(tape, error):
    with pytest.raises(error):
        ParticleFilter(FilterConfig(method="nested", n_particles=2, rollouts=1)).infer(tape)


def benchmark_cli():
    path = Path(__file__).resolve().parents[1] / "scripts/benchmark_mfsm_sim_filter.py"
    spec = spec_from_file_location("benchmark_mfsm_sim_filter", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("arguments,reason", [
    (["--seed-start", "1000000"], "development seeds"),
    (["--seed-start", "-1"], "development seeds"),
    (["--seeds", "0"], "count must be positive"),
    (["--particles", "0"], "positive integers"),
])
def test_benchmark_guards_before_simulation(tmp_path, monkeypatch, capsys, arguments, reason):
    cli = benchmark_cli()
    monkeypatch.setattr(cli, "run_paired_episode", lambda *args: pytest.fail("guard failed"))
    monkeypatch.setattr(sys, "argv", ["benchmark", "--output", str(tmp_path / "new"), *arguments])
    with pytest.raises(SystemExit):
        cli.main()
    assert reason in capsys.readouterr().err
    assert not (tmp_path / "new").exists()


def test_benchmark_preserves_existing_output(tmp_path, monkeypatch, capsys):
    cli = benchmark_cli()
    marker = tmp_path / "preserved"
    marker.write_text("existing result")
    monkeypatch.setattr(cli, "run_paired_episode", lambda *args: pytest.fail("guard failed"))
    monkeypatch.setattr(sys, "argv", ["benchmark", "--output", str(tmp_path)])
    with pytest.raises(SystemExit):
        cli.main()
    assert "new directory" in capsys.readouterr().err
    assert marker.read_text() == "existing result"


def test_benchmark_reports_timing_and_identification_without_hidden_fields(tmp_path, monkeypatch, capsys):
    cli = benchmark_cli()
    seen = []

    def paired(seed, strategies, spec, priors):
        assert len(strategies) == 1 and not strategies[0].uses_hidden_state
        trader = strategies[0]
        seen.append(seed)
        if seed == 1:
            trader.decide((PublicRow(1, 100, 0, 0),), spec)
        return {"seed": seed, "triggered": seed == 1,
                "hidden": {"must_not_serialize": True},
                "actions": {trader.name: 0}, "pnl": {trader.name: 0}}

    monkeypatch.setattr(cli, "run_paired_episode", paired)
    output = tmp_path / "new"
    monkeypatch.setattr(sys, "argv", ["benchmark", "--output", str(output),
                                      "--seeds", "2", "--particles", "4", "--rollouts", "1"])
    cli.main()
    capsys.readouterr()
    report = json.loads((output / "benchmark.json").read_text())
    assert seen == [0, 1]
    assert report["episodes"] == 2 and report["triggered"] == 1
    assert report["config"]["n_particles"] == 4
    assert report["timing"]["projected_1000_episode_seconds"] >= 0
    assert len(report["decisions"]) == 1
    assert "posterior_scenario_weights" in report["decisions"][0]["diagnostics"]
    assert "hidden" not in json.dumps(report)
