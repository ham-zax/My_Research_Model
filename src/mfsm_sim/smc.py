"""Scenario-stratified SMC² with prior-reversible pseudo-marginal moves.

Each structure carries a bootstrap filter and its full-prefix likelihood
estimate. Scenario evidence is accumulated separately from conditional
particle weights. Gaussian inputs and resampling uniforms have a fixed
tick/slot schema, allowing correlated replay without changing the target.
This is a finite Monte Carlo approximation, not proof of identification.
"""

from dataclasses import replace
from math import fsum, log, nextafter
from random import Random

import numpy as np

from .batch import BatchWorld
from .filter import (Particle, Posterior, _structure_key, _structure_masses, _systematic_indices,
                     effective_sample_size, normalize_log_weights)
from .scenarios import SCENARIOS, episode_from_coordinates, prior_coordinate_count


def _coordinate_schema(priors, scenario):
    fields = [(name, getattr(priors, name)) for name in (
        "impact", "buyer_speed", "buyer_delay", "holder_deadline", "value_volatility",
        "anchor_speed", "noise_scale", "shock_tick")]
    fields += [("news_size", priors.news_size[scenario]),
               ("dump_units", priors.dump_units[scenario])]
    for index in range(priors.holder_count):
        fields += [(f"holder_units_{index}", priors.holder_units),
                   (f"margin_distance_{index}", priors.margin_distance[scenario])]
    fields += [(name, getattr(priors, name)) for name in (
        "dealer_cash", "buyer_cash", "informed_share", "informed_speed")]
    return fields


def _active_coordinates(priors, scenario, schema):
    no_news = priors.news_size[scenario] == (0, 0)
    no_dump = priors.dump_units[scenario] == (0, 0)
    no_informed_share = priors.informed_share == (0, 0)
    active = []
    for index, (name, bounds) in enumerate(schema):
        if bounds[0] == bounds[1]:
            continue
        if no_news and name in ("informed_share", "informed_speed"):
            continue
        if no_informed_share and name == "informed_speed":
            continue
        if no_news and no_dump and name == "shock_tick":
            continue
        if priors.holder_count == 0 and name == "holder_deadline":
            continue
        active.append(index)
    return active


def _shock_block_coordinates(schema, active):
    return [index for index in active
            if schema[index][0] in ("shock_tick", "news_size", "dump_units")
            or schema[index][0].startswith("margin_distance_")]


def _checkpoint_snapshot(structures, strata):
    ancestors = {}
    shock_ticks = {}
    for s, idx in strata.items():
        group = [structures[i] for i in idx]
        ancestors[s] = len({p.ancestor for p in group})
        ticks = sorted(p.law.shock_tick for p in group if p.law.shock_tick is not None)
        if ticks:
            q25, q75 = np.percentile(ticks, [25, 75])
            shock_ticks[s] = {
                "min": int(ticks[0]), "max": int(ticks[-1]),
                "iqr": float(q75 - q25), "unique": len(set(ticks)),
            }
        else:
            shock_ticks[s] = None
    return ancestors, shock_ticks


def _coordinate_particles(rng, priors, count, shared=False):
    weights = priors.scenario_weights
    if (len(weights) != len(SCENARIOS) or any(not np.isfinite(w) or w < 0 for w in weights)
            or not fsum(weights)):
        raise ValueError("scenario prior weights must be finite and nonnegative")
    positive = [i for i, w in enumerate(weights) if w]
    if count < len(positive):
        raise ValueError("SMC2 needs at least one structure per positive-prior scenario")
    coord_count = prior_coordinate_count(priors)
    shared_coords = None
    if shared:
        max_slots = max(count // len(positive) + (pos < count % len(positive))
                        for pos in range(len(positive)))
        shared_coords = [tuple(rng.random() for _ in range(coord_count))
                         for _ in range(max_slots)]
    particles = []
    for position, scenario_index in enumerate(positive):
        slots = count // len(positive) + (position < count % len(positive))
        scenario = SCENARIOS[scenario_index]
        for slot in range(slots):
            coordinates = (shared_coords[slot] if shared_coords is not None
                           else tuple(rng.random() for _ in range(coord_count)))
            episode = episode_from_coordinates(scenario, coordinates, priors)
            particles.append(Particle(scenario, episode.law, episode.world, len(particles),
                                      _structure_key(episode.law, episode.world),
                                      weights[scenario_index] / fsum(weights) / slots, coordinates))
    return particles


def _logsumexp(values):
    peak = float(np.max(values))
    if not np.isfinite(peak):
        raise ValueError("all particle likelihoods are nonfinite")
    return peak + log(float(np.exp(values - peak).sum()))


def _noise(rng, count, states):
    return np.array([(rng.gauss(0, 1), rng.gauss(0, 1))
                     for _ in range(count * states)]).reshape(count, states, 2)


def _initial_cloud(structures, states):
    return BatchWorld(tuple(p.world for p in structures for _ in range(states)),
                      tuple(p.law for p in structures for _ in range(states)))


def _advance_cloud(batch, inner, noise, uniforms, observed, config):
    count, states = inner.shape
    flat = noise.reshape(count * states, 2)
    marks, volumes, signed = batch.advance(flat[:, 0], flat[:, 1])
    likelihood = -0.5 * (
        ((marks - observed.mark) / (observed.mark * config.mark_band)) ** 2
        + ((volumes - observed.volume) / config.volume_band) ** 2
        + ((signed - observed.signed_volume) / config.signed_volume_band) ** 2
    ).reshape(count, states)
    log_inner = np.full(inner.shape, -np.inf)
    np.log(inner, out=log_inner, where=inner > 0)
    log_weights = log_inner + likelihood
    peak = np.max(log_weights, axis=1)
    scaled = np.exp(log_weights - peak[:, None])
    total = scaled.sum(axis=1)
    increment = peak + np.log(total)
    inner = scaled / total[:, None]
    ess = 1 / np.square(inner).sum(axis=1)
    resampling = ess < states / 2
    if np.any(resampling):
        cumulative = np.cumsum(inner, axis=1)
        points = (uniforms[:, None] + np.arange(states)) / states
        selected = np.minimum((points[:, :, None] >= cumulative[:, None, :]).sum(axis=2),
                              states - 1)
        selected[~resampling] = np.arange(states)
        batch.resample((np.arange(count)[:, None] * states + selected).ravel())
        inner[resampling] = 1 / states
    return inner, increment, ess, int(resampling.sum())


def _replay(structures, noise, uniforms, tape, config):
    """Deterministic PF function of parameters and fixed-schema auxiliaries."""
    batch = _initial_cloud(structures, config.state_particles)
    inner = np.full((len(structures), config.state_particles), 1 / config.state_particles)
    log_evidence = np.zeros(len(structures))
    for tick, observed in enumerate(tape):
        inner, increment, _ess, _count = _advance_cloud(
            batch, inner, noise[:, tick], uniforms[:, tick], observed, config)
        log_evidence += increment
    return batch, inner, log_evidence


def _reflect(value):
    value %= 2
    return min(value if value <= 1 else 2 - value, nextafter(1.0, 0.0))


def _accept_move(old_log_evidence, new_log_evidence, uniform):
    log_uniform = log(uniform) if uniform else -np.inf
    return log_uniform < min(0.0, new_log_evidence - old_log_evidence)


def infer_smc2(tape, config, priors, factory=None):
    if config.backend != "numpy":
        raise ValueError("SMC2 requires the numpy backend; use method=nested for scalar checks")
    rng = Random(f"mfsm-sim-edge/filter/smc2/{config.seed}")
    structures = (_coordinate_particles(rng, priors, config.n_particles,
                                        shared=config.shared_stratum_draws)
                  if factory is None
                  else list(factory(rng, priors, config.n_particles)))
    if (len(structures) != config.n_particles or any(
            p.world.tick != 0 or p.coordinates is None for p in structures)):
        raise ValueError("SMC2 factory must supply N tick-zero structures with prior coordinates")
    structures = [replace(p, structure_key=_structure_key(p.law, p.world)) for p in structures]
    prior = np.array([p.prior_weight if p.prior_weight is not None else 1 / len(structures)
                      for p in structures])
    if np.any(~np.isfinite(prior) | (prior <= 0)):
        raise ValueError("structure prior weights must be finite and positive")
    prior /= prior.sum()
    strata = {s: np.array([i for i, p in enumerate(structures) if p.scenario == s], dtype=int)
              for s in SCENARIOS if any(p.scenario == s for p in structures)}
    log_scenario_prior = {s: log(float(prior[idx].sum())) for s, idx in strata.items()}
    scenario_evidence = {s: 0.0 for s in strata}
    log_conditional = np.empty(len(structures))
    for s, idx in strata.items():
        log_conditional[idx] = np.log(prior[idx]) - log_scenario_prior[s]
    states, count = config.state_particles, len(structures)
    batch = _initial_cloud(structures, states)
    inner = np.full((count, states), 1 / states)
    log_evidence = np.zeros(count)
    # Unobserved suffix slots are filled independently only as rows arrive.
    noise = np.zeros((count, len(tape), states, 2))
    uniforms = np.zeros((count, len(tape)))
    outer = prior.copy()
    structural_ess = effective_sample_size(_structure_masses(structures, outer))
    minimum_structural_ess = structural_ess
    last_ess = minimum_ess = effective_sample_size(tuple(w / states for w in outer
                                                        for _ in range(states)))
    mean_inner_ess = float(states)
    resampling_count = outer_resampling_count = replay_transitions = 0
    attempted = {"retained_auxiliary": 0, "fresh_auxiliary": 0}
    accepted = dict.fromkeys(attempted, 0)
    coordinate_attempted, coordinate_accepted = {}, {}
    changed_structures = 0
    schemas = {s: _coordinate_schema(priors, s) for s in strata}
    active_coordinates = {s: _active_coordinates(priors, s, schema)
                          for s, schema in schemas.items()}
    shock_blocks = {s: _shock_block_coordinates(schema, active_coordinates[s])
                    for s, schema in schemas.items()}
    checkpoint_trace = [] if config.trace_checkpoints else None
    slot_of = {}
    for idx in strata.values():
        for slot_pos, particle_index in enumerate(idx):
            slot_of[int(particle_index)] = slot_pos
    max_slots = max(len(idx) for idx in strata.values())
    for tick, observed in enumerate(tape):
        if config.shared_stratum_draws:
            shared_noise = _noise(rng, max_slots, states)
            shared_uniforms = np.array([rng.random() for _ in range(max_slots)])
            for idx in strata.values():
                noise[idx, tick] = shared_noise[:len(idx)]
                uniforms[idx, tick] = shared_uniforms[:len(idx)]
        else:
            noise[:, tick] = _noise(rng, count, states)
            uniforms[:, tick] = [rng.random() for _ in range(count)]
        inner, increment, inner_ess, resampled = _advance_cloud(
            batch, inner, noise[:, tick], uniforms[:, tick], observed, config)
        log_evidence += increment
        resampling_count += resampled
        for s, idx in strata.items():
            updated = log_conditional[idx] + increment[idx]
            normalizer = _logsumexp(updated)
            scenario_evidence[s] += normalizer
            log_conditional[idx] = updated - normalizer
        scenario_mass = normalize_log_weights(tuple(log_scenario_prior[s] + scenario_evidence[s]
                                                   for s in strata))
        for (s, idx), mass in zip(strata.items(), scenario_mass):
            outer[idx] = mass * np.exp(log_conditional[idx])
        structural_ess = effective_sample_size(_structure_masses(structures, outer))
        minimum_structural_ess = min(minimum_structural_ess, structural_ess)
        last_ess = 1 / float((outer**2 / inner_ess).sum())
        minimum_ess = min(minimum_ess, last_ess)
        mean_inner_ess = float((outer * inner_ess).sum())
        if (tick + 1) % config.move_interval and tick != len(tape) - 1:
            continue
        parent_indices = np.arange(count)
        moving = []
        resampled_scenarios = []
        resample_seed = rng.randrange(1 << 63) if config.shared_stratum_draws else None
        for s, idx in strata.items():
            conditional = np.exp(log_conditional[idx])
            grouped_ess = effective_sample_size(_structure_masses(
                [structures[i] for i in idx], conditional))
            if (effective_sample_size(tuple(conditional)) < len(idx) / 2
                    or (active_coordinates[s] and grouped_ess < len(idx) / 2)):
                resample_rng = Random(resample_seed) if resample_seed is not None else rng
                parent_indices[idx] = idx[list(_systematic_indices(conditional, resample_rng))]
                log_conditional[idx] = -log(len(idx))
                moving.extend(idx)
                resampled_scenarios.append(s)
                outer_resampling_count += 1
        if not moving:
            if checkpoint_trace is not None:
                anc, shk = _checkpoint_snapshot(structures, strata)
                checkpoint_trace.append({
                    "tick": tick + 1, "resampled_scenarios": [],
                    "scenario_log_evidence": dict(scenario_evidence),
                    "unique_ancestors": anc, "shock_tick_spread": shk,
                })
            continue
        # Copy the full extended-state record. Past scenario normalizers stay.
        batch.resample((parent_indices[:, None] * states + np.arange(states)).ravel())
        structures = [structures[i] for i in parent_indices]
        inner = inner[parent_indices].copy()
        log_evidence = log_evidence[parent_indices].copy()
        noise = noise[parent_indices].copy()
        uniforms = uniforms[parent_indices].copy()
        moving = np.array(moving, dtype=int)
        for _ in range(config.move_steps):
            proposed, chosen, fresh, accept_uniforms = [], [], [], []
            proposed_noise = noise[moving, :tick + 1].copy()
            proposed_uniforms = uniforms[moving, :tick + 1].copy()
            if config.shared_stratum_draws:
                param_seeds = [rng.randrange(1 << 63) for _ in range(max_slots)]
                aux_seeds = [rng.randrange(1 << 63) for _ in range(max_slots)]
            else:
                param_seeds = aux_seeds = None
            for position, index in enumerate(moving):
                old = structures[index]
                schema = schemas[old.scenario]
                active = active_coordinates[old.scenario]
                block = shock_blocks[old.scenario]
                coordinates = list(old.coordinates)
                p_rng = Random(param_seeds[slot_of[int(index)]]) if param_seeds is not None else rng
                a_rng = Random(aux_seeds[slot_of[int(index)]]) if aux_seeds is not None else rng
                if active and block and config.global_move_prob > 0 and p_rng.random() < config.global_move_prob:
                    for coord_index in block:
                        coordinates[coord_index] = p_rng.random()
                    name = "shock_block"
                    coordinate_attempted[name] = coordinate_attempted.get(name, 0) + 1
                elif active:
                    coordinate = p_rng.choice(active)
                    coordinates[coordinate] = _reflect(coordinates[coordinate]
                                                       + p_rng.gauss(0, config.proposal_scale))
                    name = schema[coordinate][0]
                    coordinate_attempted[name] = coordinate_attempted.get(name, 0) + 1
                else:
                    name = None
                episode = episode_from_coordinates(old.scenario, tuple(coordinates), priors)
                proposed.append(replace(old, law=episode.law, world=episode.world,
                                        structure_key=_structure_key(episode.law, episode.world),
                                        coordinates=tuple(coordinates)))
                refreshed = a_rng.random() < config.auxiliary_refresh
                if refreshed:
                    for past in range(tick + 1):
                        proposed_noise[position, past] = _noise(a_rng, 1, states)[0]
                        proposed_uniforms[position, past] = a_rng.random()
                if aux_seeds is not None:
                    accept_uniforms.append(a_rng.random())
                kind = "fresh_auxiliary" if refreshed else "retained_auxiliary"
                attempted[kind] += 1
                chosen.append(name)
                fresh.append(kind)
            proposed_batch, proposed_inner, proposed_evidence = _replay(
                proposed, proposed_noise, proposed_uniforms, tape[:tick + 1], config)
            replay_transitions += len(moving) * states * (tick + 1)
            if aux_seeds is None:
                accept_uniforms = [rng.random() for _ in moving]
            accept = [_accept_move(log_evidence[index], proposed_evidence[j], accept_uniforms[j])
                      for j, index in enumerate(moving)]
            if any(accept):
                positions = np.flatnonzero(accept)
                batch.replace((moving[positions, None] * states + np.arange(states)).ravel(),
                              proposed_batch,
                              (positions[:, None] * states + np.arange(states)).ravel())
                for j, (index, yes) in enumerate(zip(moving, accept)):
                    if not yes:
                        continue  # Retain theta, auxiliary history, logZ and cloud.
                    accepted[fresh[j]] += 1
                    if proposed[j].structure_key != structures[index].structure_key:
                        changed_structures += 1
                        if chosen[j] is not None:
                            name = chosen[j]
                            coordinate_accepted[name] = coordinate_accepted.get(name, 0) + 1
                    structures[index] = proposed[j]
                    inner[index] = proposed_inner[j]
                    log_evidence[index] = proposed_evidence[j]
                    noise[index, :tick + 1] = proposed_noise[j]
                    uniforms[index, :tick + 1] = proposed_uniforms[j]
        for (s, idx), mass in zip(strata.items(), scenario_mass):
            outer[idx] = mass * np.exp(log_conditional[idx])
        if checkpoint_trace is not None:
            anc, shk = _checkpoint_snapshot(structures, strata)
            checkpoint_trace.append({
                "tick": tick + 1, "resampled_scenarios": resampled_scenarios,
                "scenario_log_evidence": dict(scenario_evidence),
                "unique_ancestors": anc, "shock_tick_spread": shk,
            })
    particles = tuple(replace(p, world=w) for p, w in zip(
        (p for p in structures for _ in range(states)), batch.worlds()))
    weights = tuple(float(w) for w in (outer[:, None] * inner).ravel())
    masses = _structure_masses(structures, outer)
    conditional_ess = {}
    for s, idx in strata.items():
        conditional_ess[s] = effective_sample_size(_structure_masses(
            [structures[i] for i in idx], np.exp(log_conditional[idx])))
    diagnostics = {
        "scenario_log_evidence": scenario_evidence,
        "conditional_structural_ess": conditional_ess,
        "inner_ess_phase": "last assimilation before resampling and structure moves",
        "structure_resampling_count": outer_resampling_count,
        "move_attempts": attempted, "move_accepts": accepted,
        "accepted_structure_changes": changed_structures,
        "coordinate_move_attempts": coordinate_attempted,
        "coordinate_structure_changes": coordinate_accepted,
        "replay_transition_count": replay_transitions,
    }
    if checkpoint_trace is not None:
        diagnostics["checkpoint_trace"] = checkpoint_trace
    return Posterior(particles, weights, effective_sample_size(weights), last_ess,
                     minimum_ess, resampling_count, tuple(float(w) for w in outer),
                     effective_sample_size(masses), minimum_structural_ess, max(masses),
                     mean_inner_ess, diagnostics)
