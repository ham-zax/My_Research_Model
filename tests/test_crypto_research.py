"""Deterministic crypto policy checks. No market cache or remote inputs."""
from datetime import date, timedelta

import numpy as np
import pytest

from mfsm_sim.crypto_cycle_and_pairs import strategy_crypto_low_turnover_cycle as cycle
from mfsm_sim.spot_replay import build_spot_universe, run_spot_replay


def market(n=240, *, warning=None, listing=0, level=10., gap=None, volume=1e6):
    dates = tuple(str(date(2020, 1, 1) + timedelta(i)) for i in range(n))
    t = np.arange(n)
    btc = np.full(n, 100.)
    if warning is not None:
        btc[warning:] = 80.
    prices = {"BTCUSDT": btc, **{f"A{j}": level*np.exp((.001+.0001*j)*t) for j in range(3)}}
    rows = {
        sym: [dict(date=d, open=p, close=p, high=p, low=p, volume=volume)
              for i, (d, p) in enumerate(zip(dates, path))
              if sym == "BTCUSDT" or (i >= listing and i != gap)]
        for sym, path in prices.items()
    }
    return build_spot_universe(dates, rows)


def test_warning_overrides_every_schedule_and_deadband():
    u = market(warning=135)
    w, _ = cycle(u.panel, weight_deadband=1.)
    assert w[134, -1] == pytest.approx(0.)
    assert w[135:180, :-1].sum(axis=1).max() <= .25 + 1e-12
    cap_zero, _ = cycle(u.panel, btc_winter_cap=0.)
    assert (cap_zero[135:180, -1] == 1).all()
    no_alarm, _ = cycle(market().panel)
    np.testing.assert_array_equal(w[:135], no_alarm[:135])


@pytest.mark.parametrize("level", [.01, 1.01, 101.])
def test_new_listing_needs_complete_history_before_it_can_rank(level):
    u = market(n=300, listing=141, level=level)
    w, _ = cycle(u.panel)
    assert (w[:240, 1:-1] == 0).all()
    assert w[280, 1:-1].sum() > .9


def test_quote_gap_cancels_existing_targets_and_restarts_history():
    u = market(n=300, gap=150)
    w, _ = cycle(u.panel)
    assert w[149, :-1].sum() > .9
    assert (w[150:250, :-1] == 0.).all()
    assert w[285, :-1].sum() > .9



def test_exit_capacity_uses_past_volume_and_scales_with_account_size():
    from mfsm_sim.spot_replay import ExitLimits
    u = market(volume=1000)
    w = np.tile([0., 1., 0., 0., 0.], (240, 1))
    for amount in (1000., 10000.):
        b = run_spot_replay(u, w, initial_cash=amount, participation=.01,
                            exit_limits=ExitLimits())
        assert b.units[20, 1] == pytest.approx(1.)  # 1% of 10% of 1,000 units
        assert b.units[19, 1] == 0
        assert b.units[:, 1].max() <= 1. + 1e-10
    u.panel.volume[30, 1] = 0
    frozen = run_spot_replay(u, w, initial_cash=1000, participation=.01,
                             exit_limits=ExitLimits())
    assert frozen.units[31, 1] == pytest.approx(1.)
    assert frozen.metrics["failed_exits"] == 1


def test_failed_exit_cannot_be_used_to_add_risk_above_alarm_budget():
    from mfsm_sim.spot_replay import ExitLimits
    u = market()
    w = np.tile([0., 1., 0., 0., 0.], (240, 1))
    w[25:] = [0., 0., .25, 0., .75]
    depth = np.full((240, 4), 1e6)
    depth[26:29, 1] = 0
    b = run_spot_replay(u, w, initial_cash=1000, participation=.01,
                        open_depth=depth, exit_limits=ExitLimits())
    assert b.cash[25]/b.equity[25] >= .20 - 1e-10
    assert (b.units[26:29, 2] == 0).all()
    assert b.cash[29]/b.equity[29] >= .75 - 1e-10
    assert b.units[29, 2] > 0


def test_staged_entry_gets_in_before_rotation_and_recovers_gradually():
    from mfsm_sim.crypto_research import staged_targets
    u = market()
    # No trend until one day after the first scheduled trade.
    u.panel.close[:121, 1:] = u.panel.close[120, 1:]
    staged = staged_targets(u.panel)
    vanilla, _ = cycle(u.panel)
    assert vanilla[121, -1] == 1
    exposure = 1 - staged[:, -1]
    assert exposure[121] == pytest.approx(.1)
    assert exposure[123] == pytest.approx(.5)
    assert exposure[127] == pytest.approx(1.)
    assert np.allclose(staged.sum(axis=1), 1.)
    u = market(warning=135)
    u.panel.close[150:, 0] = 105.
    staged = staged_targets(u.panel)
    assert np.all(staged[135:150, -1] >= .75 - 1e-12)
    assert 0 < 1 - staged[150, -1] < 1 - staged[156, -1]


def test_winner_retained_until_pullback_and_no_future_return_changes_history():
    from mfsm_sim.crypto_research import staged_targets
    u = market()
    u.panel.close[146:, 1:] *= 2.5
    before = staged_targets(u.panel)
    assert before[146, :-1].sum() > .9
    u.panel.close[147:, 1:] *= .85
    after = staged_targets(u.panel)
    np.testing.assert_array_equal(before[:147], after[:147])
    assert after[147, :-1].sum() < .5


def test_flow_gates_are_independent_and_aligned():
    from mfsm_sim.crypto_research import FlowInputs, flow_limits
    from dataclasses import replace
    u = market()
    p = replace(u.panel, taker_buy_volume=u.panel.volume*.6)
    z = np.zeros_like(p.close)
    feed = FlowInputs(p.dates, p.symbols, z.copy(), z+100, z.copy())
    ok = flow_limits(p, feed)
    assert all(v[150, 1] == 1 for v in ok.values())
    feed.unlock_fraction[151, 1] = .1
    feed.open_interest[151, 2] = 150
    feed.daily_funding[151, 2] = .003
    changed = flow_limits(p, feed)
    assert changed["supply"][151, 1] == 0
    assert changed["spot_demand"][151, 2] < 1
    for key in ok:
        np.testing.assert_array_equal(changed[key][:151], ok[key][:151])
    with pytest.raises(ValueError):
        flow_limits(p, replace(feed, dates=p.dates[::-1]))
    with pytest.raises(ValueError):
        flow_limits(u.panel, feed)



def test_liquidity_recovery_breadth_and_leadership_are_observable_at_close():
    from dataclasses import replace
    from mfsm_sim.crypto_research import FlowInputs, flow_limits
    p = market().panel
    p = replace(p, taker_buy_volume=p.volume*.6)
    z = np.zeros_like(p.close)
    feed = FlowInputs(p.dates, p.symbols, z, z+100, z)
    p.close[149:, 0] *= 1.05
    p.close[150:, 1:] *= .80
    g = flow_limits(p, feed)
    assert g["breadth"][150, 0] == .5
    assert g["leadership"][150, 1] == .5
    assert g["recovery"][150, 1] == 0
    assert g["recovery"][151, 1] == 1


def test_frozen_selection_is_invariant_to_future_changes_and_cost_stress():
    from mfsm_sim.crypto_research import synthetic_market, compare_crypto
    universe, feed = synthetic_market()
    r = compare_crypto(universe, feed)
    assert set(r["benchmarks"]) == {"hold_btc", "half_btc_trend", "cash"}
    assert len(r["candidates"]) == 9
    assert r["counts"] == {"fit": 240, "calibration": 120, "evaluation": 120}
    assert all("double_cost_return" in row for row in r["candidates"].values())
    feed.unlock_fraction[360:] = 1.
    changed = compare_crypto(universe, feed)
    assert changed["calibration_returns"] == r["calibration_returns"]
    assert changed["selected"] == r["selected"]
    assert changed["candidates"]["supply"] != r["candidates"]["supply"]


def test_slicing_does_not_turn_frozen_marks_into_observations():
    from mfsm_sim.reality_engine import slice_panel_from_date
    p = market(n=300, listing=151).panel
    sub, _ = slice_panel_from_date(p, p.dates[10])
    np.testing.assert_array_equal(sub.observed, p.observed[10:])
    w, _ = cycle(sub)
    assert (w[:240, 1:-1] == 0.).all()


def test_sparse_bars_cannot_shorten_a_daily_window():
    from dataclasses import replace
    from mfsm_sim.crypto_research import synthetic_market, compare_crypto
    u, feed = synthetic_market()
    dates = (*u.panel.dates[:-1], "2024-05-01")
    with pytest.raises(ValueError, match="calendar"):
        compare_crypto(replace(u, panel=replace(u.panel, dates=dates)), replace(feed, dates=dates))


def test_buy_volume_cannot_be_invented_or_exceed_observed_volume():
    first = dict(date="2026-01-01", open=1, high=1, low=1, close=1, volume=12)
    second = dict(first, date="2026-01-02", taker_buy_volume=5)
    days = (first["date"], second["date"])
    with pytest.raises(ValueError, match="incomplete"):
        build_spot_universe(days, {"A": [first, second]})
    with pytest.raises(ValueError, match="outside"):
        build_spot_universe(days, {"A": [dict(first, taker_buy_volume=13), second]})
