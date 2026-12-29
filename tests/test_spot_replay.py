"""Synthetic spot fixtures only. Prices and volumes are in base units and cash."""
from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from mfsm_sim.real_strategies import strategy_dual_momentum_gtaa
from mfsm_sim.spot_replay import build_spot_universe


def days(n):
    return tuple((date(2020, 1, 1) + timedelta(days=i)).isoformat() for i in range(n))


def bars(prices, volume=1000):
    return [dict(date=d, open=p, high=p, low=p, close=p, volume=volume)
            for d, p in zip(days(len(prices)), prices) if p is not None]


def test_rank_only_complete_history_and_keep_dead_assets():
    series = {"A": bars([10, 11, 12, 13, 14, 15]),
              "B": bars([None, None, 100, 200, 500, None])}
    u = build_spot_universe(days(6), series, settlements={"B": (days(6)[5], 0.)})
    assert u.panel.dates == days(6)
    np.testing.assert_array_equal(u.observed[:, 1], [0, 0, 1, 1, 1, 0])
    w = strategy_dual_momentum_gtaa(
        u.panel, u.panel.symbols, cash_symbol=None, observed=u.observed,
        lookback_days=2, trend_sma_days=2, vol_lookback=2, top_n=1,
        rebalance_every=1, stagger_days=1, use_vol_adjusted_rank=False,
    )
    np.testing.assert_array_equal(w.argmax(axis=1), [2, 2, 0, 0, 1, 0])
    assert np.allclose(w.sum(axis=1), 1)
    assert u.panel.close[0, 1] != 100  # No backfilling from future listing prices.


def test_holes_and_invalid_settlements_cannot_fabricate_trades():
    rows = {"A": bars([10, None, 12])}
    u = build_spot_universe(days(3), rows)
    assert not u.observed[1, 0] and u.panel.close[1, 0] == 10
    with pytest.raises(ValueError):
        build_spot_universe(days(3), rows, settlements={"A": (days(3)[1], 0)})
    with pytest.raises(ValueError):
        build_spot_universe(days(3), {"A": rows["A"] * 2})
    with pytest.raises(ValueError):
        build_spot_universe(days(3), {"A": bars([10, -2, 1])})


def replay(u, weights, **kwargs):
    from mfsm_sim.reality_engine import FrictionConfig
    from mfsm_sim.spot_replay import run_spot_replay

    cost = kwargs.pop("fee", 0.)
    return run_spot_replay(
        u, np.array(weights, dtype=float), initial_cash=100., participation=.1,
        friction=FrictionConfig(base_fee_bps=cost, base_spread_bps=0), **kwargs,
    )


def test_partial_fills_use_yesterdays_volume_and_actual_funds():
    u = build_spot_universe(days(4), {"A": bars([10]*4, 20), "B": bars([10]*4)})
    weights = [[1, 0, 0], [0, 1, 0], [0, 1, 0], [0, 1, 0]]
    depth = np.full((4, 2), 100.)
    depth[2, 0] = 0  # Cannot sell A to finance B.
    bt = replay(u, weights, open_depth=depth)
    np.testing.assert_allclose(bt.units, [[0, 0], [2, 0], [2, 8], [0, 10]])
    np.testing.assert_allclose(bt.cash, [100, 80, 0, 0])
    assert bt.requested[2, 0] == -2 and bt.fills[2, 0] == 0
    assert bt.metrics["failed_exits"] == 1
    u.panel.volume[1, 0] = 1e9
    np.testing.assert_allclose(replay(u, weights).fills[1], bt.fills[1])


def test_delay_and_fee_budget_are_reconciled_independently():
    from mfsm_sim.spot_replay import reconcile
    u = build_spot_universe(days(4), {"A": bars([10, 20, 25, 30])})
    bt = replay(u, [[1, 0], [0, 1], [0, 1], [0, 1]], fee=100, delay=2)
    assert bt.units[1, 0] == 0
    assert bt.units[2, 0] == pytest.approx(100/25.25)
    assert bt.cash[-1] == pytest.approx(100/25.25*30*.99)
    for field in ("cash", "units", "fills", "fees", "equity"):
        corrupt = getattr(bt, field).copy()
        corrupt[-1] += 1.
        with pytest.raises(ValueError):
            reconcile(u, replace(bt, **{field: corrupt}))


@pytest.mark.parametrize("recovery", [0., 2.])
def test_freeze_then_terminal_event_cannot_be_escaped_or_counted_twice(recovery):
    u = build_spot_universe(days(30), {"A": bars([10, 10, None])},
                            settlements={"A": (days(30)[3], recovery)})
    with np.errstate(all="raise"):
        bt = replay(u, [[1, 0]] + [[0, 1]]*29)
    assert bt.units[2, 0] == 10
    assert bt.units[3, 0] == 0
    np.testing.assert_allclose(bt.cash[3:], recovery*10)
    assert bt.metrics["max_drawdown"] == pytest.approx(recovery/10-1)
    assert np.isfinite(bt.metrics["cvar_21d_5pct"])
    assert bt.metrics["failed_exits"] == 1



def test_order_size_and_suspension_cannot_depend_on_future_quotes():
    initial = {"A": bars([10, 10, 10, 10, 10]), "B": bars([None, None, 12, 12, 12])}
    changed = {"A": bars([10, 10, 10, 2]), "B": bars([None, None, 12, 2, 1])}
    u = build_spot_universe(days(5), initial)
    v = build_spot_universe(days(5), changed, settlements={"A": (days(5)[4], 0)})
    w = [[.5, .5, 0]] * 5
    before, after = replay(u, w), replay(v, w)
    assert before.units[2, 1] == 0  # No purchase on an unannounced listing.
    for field in ("cash", "units", "fills", "fees", "equity"):
        np.testing.assert_array_equal(getattr(before, field)[:3], getattr(after, field)[:3])


def test_position_size_and_cash_are_invariant_to_symbol_order():
    rng = np.random.default_rng(77)
    series = {s: bars(rng.uniform(2, 20, 90), volume=42) for s in ("A", "B", "C")}
    w = rng.dirichlet(np.ones(4), 90)
    depth = rng.integers(0, 4, (90, 3))
    a = replay(build_spot_universe(days(90), series), w, open_depth=depth, fee=35)
    b = replay(build_spot_universe(days(90), dict(reversed(series.items()))),
               w[:, [2, 1, 0, 3]], open_depth=depth[:, ::-1], fee=35)
    np.testing.assert_allclose(a.equity, b.equity)
    np.testing.assert_allclose(a.units, b.units[:, ::-1], atol=1e-12)
    assert np.all(a.cash >= 0) and np.all(a.units >= 0)


def test_trend_ranking_reserves_unused_slots_and_restarts_after_a_gap():
    u = build_spot_universe(days(8), {"A": bars([10, 11, 12, None, 13, 14, 15, 16])})
    w = strategy_dual_momentum_gtaa(
        u.panel, ("A",), cash_symbol=None, observed=u.observed,
        lookback_days=2, trend_sma_days=2, vol_lookback=2, top_n=2,
        rebalance_every=4, stagger_days=3,
    )
    np.testing.assert_allclose(w.sum(axis=1), 1)
    assert w[2, 0] > 0
    np.testing.assert_array_equal(w[3:6, 0], 0)
    assert 0 < w[6, 0] <= .5


def test_missing_final_quote_is_not_a_sale_or_a_bankruptcy():
    u = build_spot_universe(days(4), {"A": bars([10, 10, 9])})
    bt = replay(u, [[1, 0]]*2 + [[0, 1]]*2)
    assert bt.metrics["stale_end_value"] == pytest.approx(90)
    assert bt.cash[-1] == 0 and bt.units[-1, 0] == 10
    assert bt.metrics["failed_exits"] == 1


@pytest.mark.parametrize("delay", [-1, 0, 1.5])
def test_signal_must_precede_execution(delay):
    u = build_spot_universe(days(3), {"A": bars([10]*3)})
    with pytest.raises(ValueError):
        replay(u, [[1, 0]]*3, delay=delay)


def test_full_liquidity_zero_cost_matches_existing_open_engine():
    from mfsm_sim.reality_engine import FrictionConfig, run_realistic_spot_backtest
    u = build_spot_universe(days(5), {"A": bars([10, 12, 13, 8, 14])})
    weights = np.array([[1, 0], [.4, .6], [0, 1], [.5, .5], [0, 1]])
    simple = run_realistic_spot_backtest(
        "reference", u.panel, weights, eval_start_index=1,
        friction=FrictionConfig(base_fee_bps=0, base_spread_bps=0),
    )
    bt = replay(u, weights)
    np.testing.assert_allclose(bt.equity / bt.initial_cash, simple.equity)
