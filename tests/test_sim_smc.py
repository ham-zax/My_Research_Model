from dataclasses import replace
from math import fsum, log
from random import Random

import pytest

np = pytest.importorskip("numpy")

from mfsm_sim import smc
from mfsm_sim.batch import BatchWorld
from mfsm_sim.filter import FilterConfig, Particle, ParticleFilter
from mfsm_sim.scenarios import (Priors, draws_for, episode_from_coordinates,
                                prior_coordinate_count, sample_episode)
from mfsm_sim.world import PublicRow, step


def fixed_prior():
    return Priors(
        scenario_weights=(0.8, 0, 0.2, 0), holder_count=0, shock_tick=(3, 3),
        impact=(0.001, 0.001), buyer_speed=(600, 600), buyer_delay=(1, 1),
        holder_deadline=(2, 2), value_volatility=(0, 0), anchor_speed=(0.15, 0.15),
        noise_scale=(0, 0), dealer_cash=(40000, 40000), buyer_cash=(20000, 20000),
        informed_share=(0, 0), informed_speed=(500, 500),
        news_size={"NEWS": (5, 5), "NEWS_CASCADE": (5, 5),
                   "LIQUIDITY": (0, 0), "NULL": (0, 0)},
        dump_units={"NEWS": (0, 0), "NEWS_CASCADE": (0, 0),
                    "LIQUIDITY": (40, 40), "NULL": (0, 0)},
    )


def concentrated_factory(priors):
    # Each stratum has a deliberately skewed conditional proposal weight.
    # The decoder is deterministic here, so observations have equal likelihood.
    particles = []
    for scenario, mass in (("NEWS", 0.8), ("LIQUIDITY", 0.2)):
        for conditional in (0.95, 0.025, 0.025):
            coordinates = (0.5,) * prior_coordinate_count(priors)
            e = episode_from_coordinates(scenario, coordinates, priors)
            particles.append(Particle(scenario, e.law, e.world, len(particles),
                                      prior_weight=mass * conditional, coordinates=coordinates))
    return tuple(particles)


def test_smc2_quiet_tape_preserves_unequal_scenario_prior_after_structure_resampling():
    priors = fixed_prior()
    candidates = concentrated_factory(priors)
    posterior = ParticleFilter(FilterConfig(n_particles=6, state_particles=3,
                                            move_interval=1, auxiliary_refresh=0), priors,
                               particle_factory=lambda *args: candidates).infer(
                                   (PublicRow(1, 100, 0, 0), PublicRow(2, 100, 0, 0)))
    assert posterior.diagnostics["structure_resampling_count"] == 2
    assert posterior.diagnostics["scenario_log_evidence"] == pytest.approx(
        {"NEWS": 0, "LIQUIDITY": 0}, abs=1e-14)
    news_mass = fsum(w for p, w in zip(posterior.particles, posterior.weights) if p.scenario == "NEWS")
    assert news_mass == pytest.approx(0.8)
    assert fsum(posterior.weights) == pytest.approx(1)
    assert posterior.diagnostics["accepted_structure_changes"] == 0
    # Identical decoded structures are aggregated, even after accepted ghost moves.
    assert posterior.structural_ess == pytest.approx(1 / (0.8**2 + 0.2**2))


def test_replay_reproduces_evidence_cloud_and_adaptive_resampling_exactly(monkeypatch):
    priors = Priors()
    config = FilterConfig(n_particles=4, state_particles=8)
    structures = smc._coordinate_particles(Random(11), priors, 4)
    episode = sample_episode(7, priors)
    world, rows = episode.world, []
    for draw in draws_for(7, 80):
        world, record = step(world, episode.law, draw)
        rows.append(record.public)
    rng = Random(22)
    noise = np.stack([smc._noise(rng, 4, 8) for _ in rows], axis=1)
    offsets = np.array([[rng.random() for _ in rows] for _ in structures])
    original_noise, original_offsets = noise.copy(), offsets.copy()
    resamples = []
    original = BatchWorld.resample

    def record_resample(self, indices):
        resamples.append(tuple(indices))
        original(self, indices)

    monkeypatch.setattr(BatchWorld, "resample", record_resample)
    first = smc._replay(structures, noise, offsets, tuple(rows), config)
    second = smc._replay(structures, noise, offsets, tuple(rows), config)
    assert resamples
    assert np.array_equal(first[1], second[1])
    assert np.array_equal(first[2], second[2])
    assert first[0].worlds() == second[0].worlds()
    assert np.array_equal(noise, original_noise)
    assert np.array_equal(offsets, original_offsets)


def test_rejected_move_keeps_cloud_and_scenario_evidence(monkeypatch):
    priors = fixed_prior()
    candidates = concentrated_factory(priors)
    original = smc._replay
    attempted = []

    def bad_proposal(*args):
        batch, inner, evidence = original(*args)
        worlds = tuple(replace(w, trader=replace(w.trader, cash=w.trader.cash + 1e6))
                       for w in batch.worlds())
        attempted.append(True)
        return BatchWorld(worlds, batch.laws), inner, evidence - 10000

    monkeypatch.setattr(smc, "_replay", bad_proposal)
    monkeypatch.setattr(smc, "_accept_move", lambda *args: False)
    posterior = ParticleFilter(FilterConfig(n_particles=6, state_particles=3, move_interval=1),
                               priors, particle_factory=lambda *args: candidates).infer(
                                   (PublicRow(1, 100, 0, 0),))
    assert attempted
    assert all(p.world.trader.cash == 100000 for p in posterior.particles)
    assert posterior.diagnostics["move_accepts"] == {"retained_auxiliary": 0, "fresh_auxiliary": 0}
    assert posterior.diagnostics["scenario_log_evidence"] == pytest.approx(
        {"NEWS": 0, "LIQUIDITY": 0}, abs=1e-14)


def test_cloned_records_keep_prefix_auxiliaries_and_get_independent_extensions(monkeypatch):
    priors = fixed_prior()
    candidates = concentrated_factory(priors)
    generated, replayed = [], []
    original_noise, original_replay = smc._noise, smc._replay

    def noise(*args):
        result = original_noise(*args)
        generated.append(result.copy())
        return result

    def replay(structures, noise, uniforms, tape, config):
        replayed.append(noise.copy())
        return original_replay(structures, noise, uniforms, tape, config)

    monkeypatch.setattr(smc, "_noise", noise)
    monkeypatch.setattr(smc, "_replay", replay)
    ParticleFilter(FilterConfig(n_particles=6, state_particles=3, move_interval=1,
                                auxiliary_refresh=0), priors,
                   particle_factory=lambda *args: candidates).infer(
                       (PublicRow(1, 100, 0, 0), PublicRow(2, 100, 0, 0)))
    assert np.array_equal(replayed[0][0], replayed[0][1])
    assert len(generated) == 2
    assert not np.array_equal(generated[1][0], generated[1][1])


@pytest.mark.parametrize("refresh", [0, 0.25, 1])
def test_extended_target_detailed_balance_for_retained_and_fresh_auxiliary_mixture(refresh):
    # Exactly enumerable extended target; marginal theta is 1/2, but each
    # auxiliary state strongly favors the opposite parameter value.
    likelihood = np.array([[1.0, 9.0], [9.0, 1.0]])
    target = likelihood / likelihood.sum()
    assert target.sum(axis=1) == pytest.approx((0.5, 0.5))
    for theta in range(2):
        for aux in range(2):
            for other_aux in range(2):
                other = 1 - theta
                proposal = (1 - refresh) * (aux == other_aux) + refresh / 2
                forward = np.mean([smc._accept_move(log(likelihood[theta, aux]),
                                                     log(likelihood[other, other_aux]),
                                                     (i + 0.5) / 900) for i in range(900)])
                reverse = np.mean([smc._accept_move(log(likelihood[other, other_aux]),
                                                     log(likelihood[theta, aux]),
                                                     (i + 0.5) / 900) for i in range(900)])
                assert target[theta, aux] * proposal * forward == pytest.approx(
                    target[other, other_aux] * proposal * reverse, abs=1e-14)


def test_smc2_is_deterministic_and_only_uses_own_declared_prior():
    config = FilterConfig(n_particles=8, state_particles=3, move_interval=1, seed=12)
    tape = (PublicRow(1, 100, 0, 0), PublicRow(2, 99.9, 1, -1))
    first = ParticleFilter(config).infer(tape)
    second = ParticleFilter(config).infer(tape)
    assert first == second
    assert all(p.coordinates is not None for p in first.particles)
    assert fsum(first.weights) == pytest.approx(1)


def test_active_coordinates_exclude_scenario_inactive_controls():
    priors = Priors()
    active_names = {
        s: {smc._coordinate_schema(priors, s)[i][0]
            for i in smc._active_coordinates(priors, s, smc._coordinate_schema(priors, s))}
        for s in ("NEWS", "NEWS_CASCADE", "LIQUIDITY", "NULL")
    }
    assert {"informed_share", "informed_speed", "shock_tick", "news_size"} <= active_names["NEWS"]
    assert "dump_units" not in active_names["NEWS"]
    assert {"informed_share", "informed_speed", "shock_tick", "news_size"} <= active_names["NEWS_CASCADE"]
    assert "informed_share" not in active_names["LIQUIDITY"]
    assert "informed_speed" not in active_names["LIQUIDITY"]
    assert "shock_tick" in active_names["LIQUIDITY"]
    assert "dump_units" in active_names["LIQUIDITY"]
    assert "informed_share" not in active_names["NULL"]
    assert "informed_speed" not in active_names["NULL"]
    assert "shock_tick" not in active_names["NULL"]
    assert "news_size" not in active_names["NULL"]
    assert "dump_units" not in active_names["NULL"]
    no_holders = replace(priors, holder_count=0)
    schema = smc._coordinate_schema(no_holders, "NEWS")
    assert "holder_deadline" not in {schema[i][0] for i in smc._active_coordinates(no_holders, "NEWS", schema)}


@pytest.mark.parametrize("global_move_prob", [0.5, 1.0])
def test_global_block_move_preserves_quiet_prior_and_restores_shock_diversity(global_move_prob):
    priors = replace(
        fixed_prior(),
        shock_tick=(10, 30),
        news_size={"NEWS": (3.0, 6.0), "NEWS_CASCADE": (1.5, 3.0),
                   "LIQUIDITY": (0.0, 0.0), "NULL": (0.0, 0.0)},
        dump_units={"NEWS": (0.0, 0.0), "NEWS_CASCADE": (0.0, 0.0),
                    "LIQUIDITY": (20.0, 60.0), "NULL": (0.0, 0.0)},
    )
    candidates = concentrated_factory(priors)
    posterior = ParticleFilter(
        FilterConfig(n_particles=6, state_particles=3, move_interval=1,
                     auxiliary_refresh=0, global_move_prob=global_move_prob, seed=5),
        priors, particle_factory=lambda *args: candidates,
    ).infer((PublicRow(1, 100, 0, 0), PublicRow(2, 100, 0, 0)))
    assert posterior.diagnostics["scenario_log_evidence"] == pytest.approx(
        {"NEWS": 0, "LIQUIDITY": 0}, abs=1e-14)
    news_mass = fsum(w for p, w in zip(posterior.particles, posterior.weights) if p.scenario == "NEWS")
    assert news_mass == pytest.approx(0.8)
    assert posterior.diagnostics["coordinate_move_attempts"].get("shock_block", 0) > 0
    assert posterior.diagnostics["coordinate_structure_changes"].get("shock_block", 0) > 0
    news_shock_ticks = {p.law.shock_tick for p in posterior.particles if p.scenario == "NEWS"}
    assert len(news_shock_ticks) > 1


@pytest.mark.parametrize("global_move_prob,refresh", [(0.5, 0.25), (1.0, 0.0), (1.0, 1.0)])
def test_extended_target_detailed_balance_for_local_and_global_block_mixture(global_move_prob, refresh):
    # Enumerable 4-state parameter space (2x2 block) x 2-state auxiliary space.
    likelihood = np.array([
        [1.0, 8.0],
        [4.0, 2.0],
        [5.0, 1.0],
        [2.0, 4.0],
    ])
    target = likelihood / likelihood.sum()
    # Local move flips 1 coordinate (Hamming distance 1); global block redraws uniformly over all 4 states.
    for theta in range(4):
        for other in range(4):
            hamming = bin(theta ^ other).count("1")
            q_local = 0.5 if hamming == 1 else 0.0
            q_block = 0.25
            q_theta = (1 - global_move_prob) * q_local + global_move_prob * q_block
            for aux in range(2):
                for other_aux in range(2):
                    q_aux = (1 - refresh) * (aux == other_aux) + refresh / 2
                    proposal = q_theta * q_aux
                    forward = np.mean([smc._accept_move(log(likelihood[theta, aux]),
                                                         log(likelihood[other, other_aux]),
                                                         (i + 0.5) / 800) for i in range(800)])
                    reverse = np.mean([smc._accept_move(log(likelihood[other, other_aux]),
                                                         log(likelihood[theta, aux]),
                                                         (i + 0.5) / 800) for i in range(800)])
                    assert target[theta, aux] * proposal * forward == pytest.approx(
                        target[other, other_aux] * proposal * reverse, abs=1e-14)


def test_shared_stratum_draws_matches_pre_shock_evidence_and_preserves_unequal_prior():
    # Two scenarios with identical pre-shock dynamics (shock_tick >= 20, holder_count=0)
    # and unequal scenario priors must yield identical pre-shock scenario_log_evidence
    # and preserve the exact prior ratio under shared_stratum_draws=True.
    priors = replace(
        Priors(),
        scenario_weights=(0.75, 0.0, 0.25, 0.0),
        holder_count=0,
        shock_tick=(20, 30),
    )
    episode = sample_episode(7, priors)
    world, rows = episode.world, []
    for draw in draws_for(7, 15):
        world, record = step(world, episode.law, draw)
        rows.append(record.public)
    posterior = ParticleFilter(
        FilterConfig(n_particles=12, state_particles=4, move_interval=5,
                     global_move_prob=0.35, shared_stratum_draws=True, seed=3),
        priors,
    ).infer(tuple(rows))
    sev = posterior.diagnostics["scenario_log_evidence"]
    assert sev["NEWS"] == pytest.approx(sev["LIQUIDITY"], abs=1e-12)
    news_mass = fsum(w for p, w in zip(posterior.particles, posterior.weights) if p.scenario == "NEWS")
    assert news_mass == pytest.approx(0.75, abs=1e-12)
    assert fsum(posterior.weights) == pytest.approx(1.0)
