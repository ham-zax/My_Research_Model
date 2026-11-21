"""Public-tape nested filter for synthetic MFSM development diagnostics.

Runtime particles come from the declared ``Priors``, never from the episode
being traded. A candidate factory is an explicit test seam for controlled
identification experiments; it is not supplied by the public harness.
"""

from dataclasses import dataclass, replace
from math import exp, fsum, isfinite, log, sqrt
from random import Random
from typing import Callable

from .harness import Strategy, TradeSpec, execute_trade
from .scenarios import Priors, SCENARIOS, sample_episode
from .world import Draws, PublicRow, World, WorldLaw, step


@dataclass(frozen=True)
class FilterConfig:
    n_particles: int = 200
    rollouts: int = 4
    state_particles: int = 8
    backend: str = "numpy"
    method: str = "smc2"
    move_interval: int = 20
    move_steps: int = 1
    proposal_scale: float = 0.05
    auxiliary_refresh: float = 0.25
    global_move_prob: float = 0.0
    shared_stratum_draws: bool = False
    trace_checkpoints: bool = False
    mark_band: float = 0.0005
    volume_band: float = 1.0
    signed_volume_band: float = 1.0
    margin: float = 0.0
    disagreement_bounds: tuple[float, float] = (0.35, 0.65)
    seed: int = 0

    def __post_init__(self):
        if any(type(x) is not int or x <= 0 for x in
               (self.n_particles, self.rollouts, self.state_particles)):
            raise ValueError("particle and rollout counts must be positive integers")
        if any(not isfinite(x) or x <= 0 for x in
               (self.mark_band, self.volume_band, self.signed_volume_band)):
            raise ValueError("likelihood bands must be finite and positive")
        if not isfinite(self.margin) or self.margin < 0:
            raise ValueError("margin must be finite and nonnegative")
        low, high = self.disagreement_bounds
        if not 0 <= low <= high <= 1:
            raise ValueError("disagreement bounds must lie in [0, 1]")
        if type(self.seed) is not int:
            raise ValueError("filter seed must be an integer")
        if self.backend not in ("scalar", "numpy"):
            raise ValueError("backend must be scalar or numpy")
        if self.method not in ("nested", "smc2"):
            raise ValueError("method must be nested or smc2")
        if any(type(x) is not int or x <= 0 for x in (self.move_interval, self.move_steps)):
            raise ValueError("move interval and steps must be positive integers")
        if not isfinite(self.proposal_scale) or self.proposal_scale <= 0:
            raise ValueError("proposal scale must be finite and positive")
        if not isfinite(self.auxiliary_refresh) or not 0 <= self.auxiliary_refresh <= 1:
            raise ValueError("auxiliary refresh must lie in [0, 1]")
        if not isfinite(self.global_move_prob) or not 0 <= self.global_move_prob <= 1:
            raise ValueError("global move probability must lie in [0, 1]")
        if type(self.shared_stratum_draws) is not bool:
            raise ValueError("shared stratum draws must be a boolean")
        if type(self.trace_checkpoints) is not bool:
            raise ValueError("trace checkpoints must be a boolean")


@dataclass(frozen=True)
class Particle:
    scenario: str
    law: WorldLaw
    world: World
    ancestor: int
    structure_key: tuple[WorldLaw, World] | None = None
    prior_weight: float | None = None
    coordinates: tuple[float, ...] | None = None


@dataclass(frozen=True)
class Posterior:
    particles: tuple[Particle, ...]
    weights: tuple[float, ...]
    ess: float
    last_weighted_ess: float
    minimum_weighted_ess: float
    resampling_count: int
    structure_weights: tuple[float, ...]
    structural_ess: float
    minimum_structural_ess: float
    maximum_structure_weight: float
    mean_inner_weighted_ess: float
    diagnostics: dict | None = None


ParticleFactory = Callable[[Random, Priors, int], tuple[Particle, ...]]


def _prior_particles(rng: Random, priors: Priors, count: int) -> tuple[Particle, ...]:
    """Stratify scenarios, with prior/proposal correction on each structure.

    Small test banks with fewer slots than positive scenarios use ordinary
    prior draws. No stratification modifies the actual episode generator.
    """
    particles = []
    positive = [i for i, weight in enumerate(priors.scenario_weights) if weight > 0]
    if (len(priors.scenario_weights) != len(SCENARIOS) or not positive
            or any(not isfinite(w) or w < 0 for w in priors.scenario_weights)):
        raise ValueError("scenario prior weights must be finite and nonnegative")
    if count < len(positive):
        strata = [(priors, 1.0 / count)] * count
    else:
        total = fsum(priors.scenario_weights)
        strata = []
        for position, scenario_index in enumerate(positive):
            slots = count // len(positive) + (position < count % len(positive))
            conditional = replace(priors, scenario_weights=tuple(
                float(i == scenario_index) for i in range(len(SCENARIOS))))
            strata.extend([(conditional, priors.scenario_weights[scenario_index] / total / slots)]
                          * slots)
    for index, (conditional, weight) in enumerate(strata):
        # These are independent development-prior seeds, not the traded seed.
        episode = sample_episode(rng.randrange(1_000_000), conditional)
        particles.append(Particle(episode.scenario, episode.law, episode.world, index,
                                  prior_weight=weight))
    return tuple(particles)


def _draws(rng: Random) -> Draws:
    return Draws(rng.gauss(0.0, 1.0), rng.gauss(0.0, 1.0))


def normalize_log_weights(values: tuple[float, ...]) -> tuple[float, ...]:
    """Normalize in log space; underflow of negligible weights is harmless."""
    peak = max(values)
    if not isfinite(peak):
        raise ValueError("all particle likelihoods are nonfinite")
    scaled = tuple(exp(value - peak) for value in values)
    total = fsum(scaled)
    return tuple(value / total for value in scaled)


def effective_sample_size(weights: tuple[float, ...]) -> float:
    return 1.0 / fsum(weight * weight for weight in weights)


def action_from_expected_pnl(buy, sell, probability, margin, bounds):
    """Declared S4 rule: direction, identification gate, then the margin gate.

    Shared by the trader and the configuration selector so cached margins
    cannot drift from executed decisions.
    """
    low, high = bounds
    not_identified = low <= probability <= high
    best = 1 if buy >= sell else -1
    return (best if not not_identified and max(buy, sell) > margin else 0), not_identified


def _structure_masses(structures, weights):
    masses = {}
    for particle, weight in zip(structures, weights):
        masses[particle.structure_key] = masses.get(particle.structure_key, 0.0) + weight
    return tuple(masses.values())


def _structure_key(law, initial_world):
    """Group exactly inactive controls when measuring structural diversity.

    Informed controls cannot affect any tape or trade when no news is
    scheduled. Counting moves in those coordinates would inflate diversity.
    This key affects diagnostics/resampling triggers, never simulated laws.
    """
    changes = {}
    if law.shock_tick is None or law.news_size == 0:
        changes.update(informed_share=0.0, informed_speed=0.0)
    elif law.informed_share == 0:
        changes["informed_speed"] = 0.0
    if law.news_size == 0 and law.dump_units == 0:
        changes["shock_tick"] = None
    if not initial_world.holders:
        changes["base"] = replace(law.base, deadline=1)
    canonical = replace(law, **changes) if changes else law
    return canonical, initial_world


def systematic_resample(particles: tuple[Particle, ...], weights: tuple[float, ...],
                        rng: Random) -> tuple[Particle, ...]:
    """Duplicate immutable particles; no particle owns a mutable random stream."""
    return tuple(particles[i] for i in _systematic_indices(weights, rng))


def _systematic_indices(weights, rng):
    count = len(weights)
    offset = rng.random() / count
    selected = []
    index, cumulative = 0, weights[0]
    for slot in range(count):
        point = offset + slot / count
        while point >= cumulative and index < count - 1:
            index += 1
            cumulative += weights[index]
        selected.append(index)
    return tuple(selected)


class ParticleFilter:
    def __init__(self, config: FilterConfig = FilterConfig(), priors: Priors | None = None,
                 *, particle_factory: ParticleFactory | None = None):
        self.config = config
        self.priors = priors if priors is not None else Priors()
        self._particle_factory = particle_factory or _prior_particles
        self._custom_factory = particle_factory

    def infer(self, tape: tuple[PublicRow, ...]) -> Posterior:
        """Rebuild from tick zero and assimilate every supplied public row."""
        for index, row in enumerate(tape):
            if type(row) is not PublicRow:
                raise TypeError("filter observations must be PublicRow objects")
            if row.tick != index + 1:
                raise ValueError("filter needs the complete tape starting at tick 1")
            if (not all(isfinite(x) for x in (row.mark, row.volume, row.signed_volume))
                    or row.mark <= 0 or row.volume < 0):
                raise ValueError("public observations must be finite with positive marks")
        config = self.config
        if config.method == "smc2":
            from .smc import infer_smc2

            return infer_smc2(tape, config, self.priors, self._custom_factory)
        rng = Random(f"mfsm-sim-edge/filter/assimilation/{config.seed}")
        particles = tuple(self._particle_factory(rng, self.priors, config.n_particles))
        if len(particles) != config.n_particles or any(p.world.tick != 0 for p in particles):
            raise ValueError("factory must provide N particles at tick zero")
        structures = tuple(replace(p, structure_key=_structure_key(p.law, p.world)) for p in particles)
        prior = tuple(p.prior_weight if p.prior_weight is not None else 1.0 / len(structures)
                      for p in structures)
        if any(not isfinite(w) or w <= 0 for w in prior):
            raise ValueError("structure prior weights must be finite and positive")
        log_outer = [log(w / fsum(prior)) for w in prior]
        outer = normalize_log_weights(tuple(log_outer))
        count = config.state_particles
        groups = [tuple(p for _ in range(count)) for p in structures]
        batch = None
        if config.backend == "numpy":
            from .batch import BatchWorld

            batch = BatchWorld(tuple(p.world for group in groups for p in group),
                               tuple(p.law for group in groups for p in group))
        inner = [(1.0 / count,) * count for _ in structures]
        structural_ess = effective_sample_size(_structure_masses(structures, outer))
        minimum_structural_ess = structural_ess
        last_ess = minimum_ess = effective_sample_size(tuple(
            weight / count for weight in outer for _ in range(count)))
        mean_inner_ess = float(count)
        resampling_count = 0
        for observed in tape:
            if batch is not None:
                draws = tuple(_draws(rng) for _ in range(batch.count))
                marks, volumes, signed = batch.advance(
                    [draw.value_shock for draw in draws], [draw.noise_order for draw in draws])
                likelihoods = -0.5 * (
                    ((marks - observed.mark) / (observed.mark * config.mark_band)) ** 2
                    + ((volumes - observed.volume) / config.volume_band) ** 2
                    + ((signed - observed.signed_volume) / config.signed_volume_band) ** 2)
            inner_ess = []
            for index, (group, weights) in enumerate(zip(groups, inner)):
                advanced, log_weights = [], []
                for state_index, (particle, weight) in enumerate(zip(group, weights)):
                    if batch is None:
                        world, record = step(particle.world, particle.law, _draws(rng))
                        advanced.append(replace(particle, world=world))
                        simulated = record.public
                        residuals = (
                            (simulated.mark - observed.mark) / (observed.mark * config.mark_band),
                            (simulated.volume - observed.volume) / config.volume_band,
                            (simulated.signed_volume - observed.signed_volume)
                            / config.signed_volume_band,
                        )
                        # Constants depend only on the observed row and bands.
                        likelihood = -0.5 * fsum(value * value for value in residuals)
                    else:
                        advanced.append(particle)
                        likelihood = float(likelihoods[index * count + state_index])
                    log_weights.append(log(weight) + likelihood if weight else float("-inf"))
                peak = max(log_weights)
                log_evidence = peak + log(fsum(exp(w - peak) for w in log_weights))
                log_outer[index] += log_evidence
                groups[index] = tuple(advanced)
                inner[index] = normalize_log_weights(tuple(log_weights))
                inner_ess.append(effective_sample_size(inner[index]))
            # Keep unnormalized log evidence, even when a structure's present
            # normalized mass underflows. Later observations can revive it.
            outer = normalize_log_weights(tuple(log_outer))
            structural_ess = effective_sample_size(_structure_masses(structures, outer))
            minimum_structural_ess = min(minimum_structural_ess, structural_ess)
            combined = tuple(w * v for w, vs in zip(outer, inner) for v in vs)
            last_ess = effective_sample_size(combined)
            minimum_ess = min(minimum_ess, last_ess)
            mean_inner_ess = fsum(w * ess for w, ess in zip(outer, inner_ess))
            resampled = list(range(config.n_particles * count))
            did_resample = False
            for index, ess in enumerate(inner_ess):
                if ess < count / 2:
                    selected = _systematic_indices(inner[index], rng)
                    groups[index] = tuple(groups[index][i] for i in selected)
                    resampled[index * count:(index + 1) * count] = [index * count + i
                                                                  for i in selected]
                    inner[index] = (1.0 / count,) * count
                    resampling_count += 1
                    did_resample = True
            if batch is not None and did_resample:
                batch.resample(resampled)
        particles = tuple(p for group in groups for p in group)
        if batch is not None:
            particles = tuple(replace(p, world=w) for p, w in zip(particles, batch.worlds()))
        weights = tuple(w * v for w, vs in zip(outer, inner) for v in vs)
        return Posterior(particles, weights, effective_sample_size(weights),
                         last_ess, minimum_ess, resampling_count, outer, structural_ess,
                         minimum_structural_ess, max(_structure_masses(structures, outer)),
                         mean_inner_ess)


class MFSMTrader(Strategy):
    """S4: trade expected particle P&L only when action direction is identified."""

    name = "S4_mfsm"

    def __init__(self, config: FilterConfig = FilterConfig(), priors: Priors | None = None,
                 *, particle_factory: ParticleFactory | None = None):
        self.config = config
        self.filter = ParticleFilter(config, priors, particle_factory=particle_factory)
        self.last_diagnostics: dict | None = None

    def decide(self, tape: tuple[PublicRow, ...], spec: TradeSpec) -> int:
        self.last_diagnostics = None
        posterior = self.filter.infer(tape)
        rng = Random(f"mfsm-sim-edge/filter/future/{self.config.seed}")
        buy_terms, sell_terms, buy_probability = [], [], []
        scenario_weights = {scenario: 0.0 for scenario in SCENARIOS}
        future_ticks = spec.horizon + max(1, spec.unwind_slack)
        active = [(p, w) for p, w in zip(posterior.particles, posterior.weights) if w]
        batched_pnls = None
        if self.config.backend == "numpy" and active:
            import numpy as np
            from .batch import execute_trades_many

            # Draw in the same particle/rollout order as the scalar reference.
            future_draws = []
            for _particle, _weight in active:
                for _ in range(self.config.rollouts):
                    path = tuple(_draws(rng) for _ in range(future_ticks))
                    future_draws.append([(d.value_shock, d.noise_order) for d in path])
            flat = np.array(future_draws)
            paired = np.repeat(flat, 2, axis=0).transpose(1, 0, 2)
            worlds = tuple(p.world for p, _w in active for _ in range(self.config.rollouts * 2))
            laws = tuple(p.law for p, _w in active for _ in range(self.config.rollouts * 2))
            actions = np.tile((1, -1), len(active) * self.config.rollouts)
            result = execute_trades_many(worlds, laws, paired, actions, spec)
            batched_pnls = result["pnl"].reshape(len(active), self.config.rollouts, 2).mean(axis=1)
        for index, (particle, weight) in enumerate(active):
            buys, sells = [], []
            if batched_pnls is None:
                for _ in range(self.config.rollouts):
                    draws = tuple(_draws(rng) for _ in range(future_ticks))
                    # Fresh across rollouts/particles; common within each action pair.
                    buys.append(execute_trade(particle.world, particle.law, draws, 1, spec)["pnl"])
                    sells.append(execute_trade(particle.world, particle.law, draws, -1, spec)["pnl"])
                buy, sell = fsum(buys) / self.config.rollouts, fsum(sells) / self.config.rollouts
            else:
                buy, sell = (float(x) for x in batched_pnls[index])
            buy_terms.append(weight * buy)
            sell_terms.append(weight * sell)
            buy_probability.append(weight * (buy > sell))
            scenario_weights[particle.scenario] += weight
        buy, sell, probability = fsum(buy_terms), fsum(sell_terms), fsum(buy_probability)
        action, not_identified = action_from_expected_pnl(
            buy, sell, probability, self.config.margin, self.config.disagreement_bounds)
        structural_parameters = {}
        structures = posterior.particles[::self.config.state_particles]
        total = fsum(posterior.structure_weights)
        for field in ("impact", "buyer_speed", "delay", "value_volatility", "anchor_speed",
                      "noise_scale", "news_size", "dump_units"):
            values = tuple(getattr(p.law.base if field in ("impact", "buyer_speed", "delay")
                                   else p.law, field) for p in structures)
            mean = fsum(w * x for w, x in zip(posterior.structure_weights, values)) / total
            variance = fsum(w * (x - mean)**2 for w, x in
                            zip(posterior.structure_weights, values)) / total
            structural_parameters[field] = {"mean": mean, "sd": sqrt(variance)}
        self.last_diagnostics = {
            "method": self.config.method,
            "posterior_scenario_weights": scenario_weights,
            "ess": posterior.ess,
            "last_weighted_ess": posterior.last_weighted_ess,
            "minimum_weighted_ess": posterior.minimum_weighted_ess,
            "structural_ess": posterior.structural_ess,
            "minimum_structural_ess": posterior.minimum_structural_ess,
            "maximum_structure_weight": posterior.maximum_structure_weight,
            "mean_inner_weighted_ess": posterior.mean_inner_weighted_ess,
            "resampling_count": posterior.resampling_count,
            "particle_diversity": len({p.ancestor for p in posterior.particles}),
            "unique_structural_particles": len({p.structure_key for p in posterior.particles}),
            "particle_count": len(posterior.particles),
            "structure_candidate_count": self.config.n_particles,
            "state_particles_per_structure": self.config.state_particles,
            "backend": self.config.backend,
            "structural_parameters": structural_parameters,
            "buy_expected_pnl": buy, "sell_expected_pnl": sell,
            "p_buy_beats_sell": probability,
            "action": action, "not_identified": not_identified,
        }
        if posterior.diagnostics:
            self.last_diagnostics.update(posterior.diagnostics)
        return action
