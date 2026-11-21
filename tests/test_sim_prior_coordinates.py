from dataclasses import replace
from math import floor, nextafter

import pytest

from mfsm_sim.scenarios import (
    Priors, SCENARIOS, episode_from_coordinates, prior_coordinate_count, sample_episode,
)


@pytest.mark.parametrize("holders", [0, 1, 8])
def test_coordinate_schema_includes_fixed_draws_for_every_scenario(holders):
    priors = replace(Priors(), holder_count=holders, impact=(0.001, 0.001))
    count = prior_coordinate_count(priors)
    assert count == 14 + 2 * holders
    for scenario in SCENARIOS:
        episode = episode_from_coordinates(scenario, (0.5,) * count, priors)
        assert len(episode.world.holders) == holders
        assert episode.law.base.impact == 0.001
        assert episode.law.base.buyer_speed == 350
        assert episode.law.informed_share == pytest.approx(0.6)


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_distinct_coordinates_map_to_declared_order_and_bounds(scenario):
    priors = replace(Priors(), holder_count=2)
    coordinates = tuple(i / 18 for i in range(18))
    episode = episode_from_coordinates(scenario, coordinates, priors)

    def continuous(bounds, index):
        low, high = bounds
        return low + (high - low) * coordinates[index]

    def integer(bounds, index):
        low, high = bounds
        return low + floor(coordinates[index] * (high - low + 1))

    law, world = episode.law, episode.world
    assert episode.seed == 0 and episode.scenario == scenario
    assert law.base.impact == continuous(priors.impact, 0)
    assert law.base.buyer_speed == continuous(priors.buyer_speed, 1)
    assert law.base.delay == integer(priors.buyer_delay, 2)
    assert law.base.deadline == integer(priors.holder_deadline, 3)
    assert law.value_volatility == continuous(priors.value_volatility, 4)
    assert law.anchor_speed == continuous(priors.anchor_speed, 5)
    assert law.noise_scale == continuous(priors.noise_scale, 6)
    assert law.shock_tick == integer(priors.shock_tick, 7)
    assert law.news_size == continuous(priors.news_size[scenario], 8)
    assert law.dump_units == continuous(priors.dump_units[scenario], 9)
    for i, holder in enumerate(world.holders):
        units = continuous(priors.holder_units, 10 + 2 * i)
        distance = continuous(priors.margin_distance[scenario], 11 + 2 * i)
        assert holder.account.units == units
        assert episode.hidden["margin_distances"][i] == distance
        assert holder.debt == ((1 - distance) * (1 - priors.maintenance)
                               * priors.initial_value * units)
    assert world.dealer.cash == continuous(priors.dealer_cash, 14)
    assert world.buyer.cash == continuous(priors.buyer_cash, 15)
    assert law.informed_share == continuous(priors.informed_share, 16)
    assert law.informed_speed == continuous(priors.informed_speed, 17)
    assert world.dumper.units == law.dump_units


@pytest.mark.parametrize("coordinate,endpoint", [(0.0, 0), (nextafter(1.0, 0.0), 1)])
def test_lower_and_upper_coordinates_cover_inclusive_integer_endpoints(coordinate, endpoint):
    priors = Priors()
    episode = episode_from_coordinates("NEWS", (coordinate,) * prior_coordinate_count(priors), priors)
    assert episode.law.base.delay == priors.buyer_delay[endpoint]
    assert episode.law.base.deadline == priors.holder_deadline[endpoint]
    assert episode.law.shock_tick == priors.shock_tick[endpoint]
    assert episode.law.base.impact == pytest.approx(priors.impact[endpoint])
    assert episode.law.news_size == pytest.approx(priors.news_size["NEWS"][endpoint])
    assert episode.world.holders[0].account.units == pytest.approx(priors.holder_units[endpoint])


@pytest.mark.parametrize("coordinate,expected", [(0, 2), (0.249, 2), (0.25, 3),
                                                  (0.5, 4), (0.75, 5)])
def test_integer_coordinate_bins_are_uniform_and_fixed_integer_slots_remain(coordinate, expected):
    priors = replace(Priors(), buyer_delay=(2, 5), holder_deadline=(3, 3), shock_tick=(70, 70))
    coordinates = [0.5] * prior_coordinate_count(priors)
    coordinates[2] = coordinate
    coordinates[8] = 0.25
    episode = episode_from_coordinates("NEWS", tuple(coordinates), priors)
    assert episode.law.base.delay == expected
    assert episode.law.base.deadline == 3
    assert episode.law.shock_tick == 70
    assert episode.law.news_size == 3.75


def fixed_prior():
    return Priors(
        impact=(0.001, 0.001), dealer_cash=(20_000, 20_000), buyer_speed=(400, 400),
        buyer_delay=(3, 3), buyer_cash=(8_000, 8_000), holder_units=(10, 10),
        holder_deadline=(2, 2), value_volatility=(0, 0), anchor_speed=(0.5, 0.5),
        noise_scale=(0, 0), shock_tick=(80, 80), informed_share=(0, 0),
        informed_speed=(500, 500),
        news_size={s: (2, 2) if s in ("NEWS", "NEWS_CASCADE") else (0, 0)
                   for s in SCENARIOS},
        dump_units={s: (30, 30) if s == "LIQUIDITY" else (0, 0) for s in SCENARIOS},
        margin_distance={s: (0.05, 0.05) for s in SCENARIOS},
    )


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_fixed_conditional_prior_matches_seeded_law_world_and_hidden(scenario):
    priors = replace(fixed_prior(), scenario_weights=tuple(float(s == scenario) for s in SCENARIOS))
    coordinates = tuple((i + 1) / 31 for i in range(prior_coordinate_count(priors)))
    decoded = episode_from_coordinates(scenario, coordinates, priors)
    for seed in (0, 11, 31):
        sampled = sample_episode(seed, priors)
        assert sampled.scenario == decoded.scenario
        assert sampled.law == decoded.law
        assert sampled.world == decoded.world
        assert sampled.hidden == decoded.hidden


def test_coordinate_decoder_is_deterministic_and_scenario_is_separate():
    priors = Priors()
    coordinates = (0.4,) * prior_coordinate_count(priors)
    first = episode_from_coordinates("NEWS", coordinates, priors)
    assert first == episode_from_coordinates("NEWS", coordinates, priors)
    liquidity = episode_from_coordinates("LIQUIDITY", coordinates, priors)
    assert first.law.base == liquidity.law.base
    assert first.world.buyer == liquidity.world.buyer
    assert first.law.news_size > 0 and liquidity.law.news_size == 0
    assert first.law.dump_units == 0 and liquidity.law.dump_units > 0


@pytest.mark.parametrize("bad", [-0.001, 1.0, float("nan"), float("inf"),
                                  float("-inf"), None, "0.5"])
def test_invalid_coordinate_values_are_rejected(bad):
    priors = Priors()
    coordinates = [0.5] * prior_coordinate_count(priors)
    coordinates[-1] = bad
    with pytest.raises(ValueError, match="finite.*\\[0, 1\\)"):
        episode_from_coordinates("NEWS", tuple(coordinates), priors)


@pytest.mark.parametrize("extra", [-1, 1])
def test_coordinate_count_must_match_exactly(extra):
    priors = Priors()
    with pytest.raises(ValueError, match="exact prior coordinate count"):
        episode_from_coordinates("NEWS", (0.5,) * (prior_coordinate_count(priors) + extra), priors)


def test_unknown_scenario_is_rejected():
    priors = Priors()
    with pytest.raises(ValueError, match="unknown prior scenario"):
        episode_from_coordinates("OTHER", (0.5,) * prior_coordinate_count(priors), priors)
