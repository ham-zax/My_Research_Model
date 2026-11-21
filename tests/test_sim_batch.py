from dataclasses import replace

import pytest

np = pytest.importorskip("numpy")

from mfsm_reference.economy import Account, Parameters
from mfsm_sim.batch import BatchWorld, execute_trades_many
from mfsm_sim.harness import TradeSpec, execute_trade
from mfsm_sim.scenarios import draws_for, sample_episode
from mfsm_sim.world import Draws, Holder, World, WorldLaw, mark, step


def assert_world_equal(actual, expected):
    # Floating-point transcendentals use NumPy rather than libm. Check every
    # continuous field closely, and every discrete transition exactly.
    assert actual.tick == expected.tick
    assert len(actual.holders) == len(expected.holders)
    assert (actual.value, actual.anchor) == pytest.approx(
        (expected.value, expected.anchor), rel=2e-12, abs=2e-10)
    assert actual.signals == pytest.approx(expected.signals, rel=2e-12, abs=2e-12)
    for name in ("dealer", "buyer", "noise", "dumper", "trader", "informed"):
        a, b = getattr(actual, name), getattr(expected, name)
        assert a.cash == pytest.approx(b.cash, rel=2e-12, abs=2e-8)
        assert a.units == pytest.approx(b.units, rel=2e-12, abs=2e-10)
    for a, b in zip(actual.holders, expected.holders):
        assert a.mode == b.mode
        assert a.breach_ticks == b.breach_ticks
        assert a.debt == b.debt
        assert a.account.cash == pytest.approx(b.account.cash, rel=2e-12, abs=2e-8)
        assert a.account.units == pytest.approx(b.account.units, rel=2e-12, abs=2e-10)


def assert_path(worlds, laws, draw_array, orders):
    batch = BatchWorld(worlds, laws)
    scalar = worlds
    holder_sales = False
    modes = set()
    for draws, tick_orders in zip(draw_array, orders):
        prices, volume, signed = batch.advance(draws[:, 0], draws[:, 1], tick_orders)
        transitions = tuple(step(w, law, Draws(*draw), order)
                            for w, law, draw, order in zip(scalar, laws, draws, tick_orders))
        scalar = tuple(result[0] for result in transitions)
        for i, (actual, (expected, record)) in enumerate(zip(batch.worlds(), transitions)):
            assert_world_equal(actual, expected)
            assert prices[i] == pytest.approx(record.public.mark, rel=2e-12, abs=2e-10)
            assert volume[i] == pytest.approx(record.public.volume, rel=2e-12, abs=2e-9)
            assert signed[i] == pytest.approx(record.public.signed_volume, rel=2e-12, abs=2e-9)
            holder_sales |= any(x > 0 for x in record.holder_sales)
            modes.update(h.mode for h in actual.holders)
            assert 0 <= actual.dealer.units <= laws[i].base.inventory_limit
            for name in ("dealer", "buyer", "noise", "dumper", "trader", "informed"):
                account = getattr(actual, name)
                assert account.cash >= 0 and account.units >= 0
    return batch, scalar, holder_sales, modes


def test_development_seed_paths_cover_shocks_and_cascades():
    seeds = (0, 3, 7, 13, 23, 38, 101, 999)
    episodes = tuple(sample_episode(seed) for seed in seeds)
    draws = np.array([[(d.value_shock, d.noise_order) for d in draws_for(seed, 110)]
                      for seed in seeds]).transpose(1, 0, 2)
    orders = np.array([[(-5.0, 0.0, 5.0)[(tick + i) % 3] for i in range(len(seeds))]
                       for tick in range(110)])
    _, _, sales, _ = assert_path(tuple(e.world for e in episodes), tuple(e.law for e in episodes),
                                 draws, orders)
    assert sales


def corner_worlds():
    worlds, laws = [], []
    for curve in ("exponential", "hyperbolic"):
        for impact in (0.0, 0.008):
            for delay in (0, 1, 4):
                base = Parameters(value=100, impact=impact, inventory_limit=30,
                                  buyer_speed=50, delay=delay, deadline=2,
                                  impact_curve=curve,
                                  liquidation_rule="fixed_lot" if delay == 1 else "restore_target")
                law = WorldLaw(base, value_volatility=0.003, anchor_speed=0.5,
                               reference_inventory=10, noise_scale=20, shock_tick=2,
                               news_size=12, dump_units=10, informed_share=0.7,
                               informed_speed=500, terminal_liquidation=delay != 1)
                world = World(value=100, anchor=100,
                              dealer=Account(40 if delay == 1 else 2000, 10),
                              buyer=Account(5, 4), noise=Account(30, 15),
                              dumper=Account(0, 10), trader=Account(50, 2),
                              informed=Account(0, 5),
                              holders=() if delay == 0 else (
                                  Holder(Account(0, 8), 580),
                                  Holder(Account(0, 3), 250, 1, "MARGIN"),
                                  Holder(Account(0, 2), 230),
                                  Holder(Account(0, 1), 40, 2, "MARGIN_FAILURE")),
                              signals=() if delay == 0 else tuple([0.02] * delay))
                worlds.append(world)
                laws.append(law)
    # Start-of-tick default freezes without advancing tick/history; the empty
    # holder set also freezes by the scalar all(empty) convention.
    worlds.extend((replace(worlds[-1], holders=(Holder(Account(0, 2), 1000),)),
                   replace(worlds[0], holders=())))
    laws.extend((replace(laws[-1], freeze_when_all_terminal=True),
                 replace(laws[0], freeze_when_all_terminal=True)))
    return tuple(worlds), tuple(laws)


def test_heterogeneous_corner_laws_and_account_constraints():
    worlds, laws = corner_worlds()
    draws = np.array([[(d.value_shock, d.noise_order) for d in draws_for(50 + i, 15)]
                      for i in range(len(worlds))]).transpose(1, 0, 2)
    orders = np.array([[(-100.0, 100.0, 0.0)[(tick + i) % 3] for i in range(len(worlds))]
                       for tick in range(15)])
    batch, _, sales, modes = assert_path(worlds, laws, draws, orders)
    assert sales
    assert {"DEFAULT", "MARGIN_FAILURE"} <= modes
    assert batch.worlds()[-1] == worlds[-1]
    assert batch.worlds()[-2].tick == worlds[-2].tick
    assert batch.worlds()[-2].holders[0].mode == "DEFAULT"


def test_resample_copies_full_state_and_laws_without_aliasing():
    worlds, laws = corner_worlds()
    batch = BatchWorld(worlds, laws)
    batch.advance(np.full(len(worlds), 0.5), np.zeros(len(worlds)))
    old = batch.worlds()
    indices = np.array([5, 0, 5, 8, 2])
    batch.resample(indices)
    assert batch.count == len(indices)
    assert batch.laws == tuple(laws[i] for i in indices)
    assert batch.worlds() == tuple(old[i] for i in indices)
    orders = np.array([1.0, 0.0, -1.0, 0.0, 0.0])
    batch.advance(np.zeros(batch.count), np.zeros(batch.count), orders)
    for actual, i, order in zip(batch.worlds(), indices, orders):
        expected, _ = step(old[i], laws[i], trader_order=order)
        assert_world_equal(actual, expected)
    assert batch.worlds()[0].trader != batch.worlds()[2].trader
    # Values handed out by marks() are snapshots, rather than mutable state.
    marks = batch.marks()
    marks[:] = 0
    assert np.all(batch.marks() > 0)


def test_active_mask_leaves_stopped_worlds_completely_unchanged():
    worlds, laws = corner_worlds()
    batch = BatchWorld(worlds, laws)
    active = np.arange(len(worlds)) % 2 == 0
    prices, volumes, signed = batch.advance(np.ones(len(worlds)), np.ones(len(worlds)),
                                           np.ones(len(worlds)), active=active)
    for i, (actual, world, law) in enumerate(zip(batch.worlds(), worlds, laws)):
        if active[i]:
            expected, _ = step(world, law, Draws(1, 1), 1)
            assert_world_equal(actual, expected)
        else:
            assert actual == world
            assert prices[i] == pytest.approx(mark(world, law), rel=2e-15)
            assert volumes[i] == signed[i] == 0


@pytest.mark.parametrize("horizon", (0, 6))
def test_paired_trade_pnl_matches_scalar_with_fees_and_residuals(horizon):
    worlds, laws = corner_worlds()
    episodes = tuple(sample_episode(i) for i in (2, 7, 42))
    worlds += tuple(e.world for e in episodes)
    laws += tuple(replace(e.law, shock_tick=3) for e in episodes)
    spec = TradeSpec(horizon=horizon, size=8, fee_bps=23, unwind_slack=4)
    actions = np.array([(-1, 1, 0)[i % 3] for i in range(len(worlds))])
    draws = np.array([[(d.value_shock, d.noise_order) for d in draws_for(300 + i, 16)]
                      for i in range(len(worlds))]).transpose(1, 0, 2)
    results = execute_trades_many(worlds, laws, draws, actions, spec)
    for i, (world, law, action) in enumerate(zip(worlds, laws, actions)):
        scalar_draws = tuple(Draws(*draw) for draw in draws[:, i])
        expected = execute_trade(world, law, scalar_draws, int(action), spec)
        for name in ("pnl", "filled", "residual"):
            assert results[name][i] == pytest.approx(expected[name], rel=2e-10, abs=3e-8)
    assert np.any(results["filled"] != 0)
    assert np.any(results["residual"] != 0)


def test_trade_stops_each_world_at_its_own_unwind_tick(monkeypatch):
    world = sample_episode(1).world
    base = Parameters(value=100, impact=0, inventory_limit=400, buyer_speed=0, delay=0)
    law = WorldLaw(base, reference_inventory=150, noise_scale=1000)
    # Both enter longs. The rich dealer exits at the first unwind; the other
    # has exhausted its cash on noise sales and retains an illiquid residual.
    worlds = (replace(world, holders=(), dealer=Account(1e8, 150)),
              replace(world, holders=(), dealer=Account(0, 150)))
    spec = TradeSpec(size=5, horizon=2, fee_bps=5)
    draws = np.zeros((8, 2, 2))
    draws[1, :, 1] = -0.1
    seen = []
    advance = BatchWorld.advance

    def spy(self, *args, **kwargs):
        seen.append(kwargs["active"].copy())
        return advance(self, *args, **kwargs)

    monkeypatch.setattr(BatchWorld, "advance", spy)
    results = execute_trades_many(worlds, (law, law), draws, (1, 1), spec)
    assert seen[3].tolist() == [False, True]
    assert results["residual"][0] == 0
    assert results["residual"][1] == 5
    for i, world in enumerate(worlds):
        expected = execute_trade(world, law, tuple(Draws(*d) for d in draws[:, i]), 1, spec)
        assert results["pnl"][i] == pytest.approx(expected["pnl"], abs=1e-12)


def test_shape_and_index_validation():
    episode = sample_episode(0)
    with pytest.raises(ValueError):
        BatchWorld((), ())
    batch = BatchWorld((episode.world,), (episode.law,))
    with pytest.raises(ValueError):
        batch.advance(np.zeros(2), np.zeros(1))
    with pytest.raises(ValueError):
        batch.resample([0.5])
    with pytest.raises(IndexError):
        batch.resample([-1])
    with pytest.raises(ValueError):
        execute_trades_many((episode.world,), (episode.law,), np.zeros((2, 1, 2)),
                            (1,), TradeSpec(horizon=2))
    result = execute_trades_many((episode.world,), (episode.law,), np.zeros((0, 1, 2)),
                                 (0,), TradeSpec())
    assert all(values.tolist() == [0] for values in result.values())


def test_filled_quantity_preserves_sub_ulp_inventory_orders():
    episode = sample_episode(0)
    world = replace(episode.world, holders=(), trader=Account(1e6, 1e6))
    spec = TradeSpec(size=1e-12, horizon=1)
    draws = np.zeros((3, 1, 2))
    expected = execute_trade(world, episode.law, (Draws(),) * 3, 1, spec)
    actual = execute_trades_many((world,), (episode.law,), draws, (1,), spec)
    assert expected["filled"] == 1e-12
    assert actual["filled"][0] == expected["filled"]


def test_replace_expands_storage_preserves_laws_and_copies_source_clones(monkeypatch):
    worlds, laws = corner_worlds()
    target = BatchWorld((worlds[0], worlds[3], worlds[0], worlds[3]),
                        (laws[0], laws[3], laws[0], laws[3]))
    target.advance(np.zeros(4), np.ones(4))
    before, before_laws = target.worlds(), target.laws
    episodes = tuple(sample_episode(seed) for seed in (0, 7, 42))
    source_laws = tuple(replace(e.law, reference_inventory=150.25,
                               base=replace(e.law.base, inventory_limit=400.75,
                                            buyer_speed=250.125)) for e in episodes)
    source = BatchWorld(tuple(e.world for e in episodes), source_laws)
    for _ in range(3):
        source.advance(np.full(3, 0.3), np.full(3, -0.5))
    source_worlds = source.worlds()

    def forbidden_materialization(self):
        raise AssertionError("replace must not materialize scalar worlds")

    with monkeypatch.context() as patch:
        patch.setattr(BatchWorld, "worlds", forbidden_materialization)
        target.replace([0, 2], source, [1, 1])
    expected = (source_worlds[1], before[1], source_worlds[1], before[3])
    assert target.worlds() == expected
    assert target.laws == (source_laws[1], before_laws[1], source_laws[1], before_laws[3])
    assert target.count == 4
    # Separate destination clones, and a still-independent source batch.
    orders = np.array([1.0, 0.0, -1.0, 0.0])
    target.advance(np.zeros(4), np.zeros(4), orders)
    for actual, world, law, order in zip(target.worlds(), expected, target.laws, orders):
        scalar, _ = step(world, law, trader_order=order)
        assert_world_equal(actual, scalar)
    assert target.worlds()[0].trader != target.worlds()[2].trader
    assert source.worlds() == source_worlds
    target_worlds = target.worlds()
    source.advance(np.ones(3), np.ones(3), np.ones(3))
    assert target.worlds() == target_worlds


def test_replace_narrow_states_clears_padding_and_supports_self_replacement():
    episodes = tuple(sample_episode(seed) for seed in (3, 7, 13, 23))
    target = BatchWorld(tuple(e.world for e in episodes), tuple(e.law for e in episodes))
    for _ in range(3):
        target.advance(np.ones(4), np.zeros(4))
    before, laws_before = target.worlds(), target.laws
    worlds, laws = corner_worlds()
    source = BatchWorld((worlds[0], worlds[3]), (laws[0], laws[3]))
    # Default source indices select the complete small batch in order.
    target.replace([1, 3], source)
    expected = (before[0], worlds[0], before[2], worlds[3])
    assert target.worlds() == expected
    assert target.laws == (laws_before[0], laws[0], laws_before[2], laws[3])
    for _ in range(2):
        target.advance(np.full(4, 0.5), np.full(4, 0.5))
        expected = tuple(step(w, law, Draws(0.5, 0.5))[0]
                         for w, law in zip(expected, target.laws))
        for actual, scalar in zip(target.worlds(), expected):
            assert_world_equal(actual, scalar)
    before, laws_before = target.worlds(), target.laws
    target.replace([0, 1], target, [1, 0])
    assert target.worlds() == (before[1], before[0], before[2], before[3])
    assert target.laws == (laws_before[1], laws_before[0], laws_before[2], laws_before[3])
    # Last source wins for repeated target rows; cloned sources remain valid.
    before = target.worlds()
    target.replace([0, 0, 2], target, [1, 3, 3])
    assert target.worlds() == (before[3], before[1], before[3], before[3])


def test_replace_validates_indices_before_mutating_and_accepts_empty_selection():
    episode = sample_episode(0)
    target = BatchWorld((episode.world,), (episode.law,))
    source = BatchWorld((episode.world,), (episode.law,))
    for destination, selected, error in (([1], [0], IndexError),
                                        ([0], [-1], IndexError),
                                        ([0.5], [0], ValueError),
                                        ([0], [0.5], ValueError),
                                        ([0], [], ValueError),
                                        ([[0]], [0], ValueError)):
        with pytest.raises(error):
            target.replace(destination, source, selected)
        assert target.worlds() == (episode.world,)
    with pytest.raises(IndexError):
        target.replace([0, 0], source)
    target.replace([], source)
    assert target.worlds() == (episode.world,)
