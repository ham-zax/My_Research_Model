import numpy as np
from mfsm_sim.bitcoin_branches import retry, regimes, episodes
from mfsm_sim.spot_replay import build_spot_universe


def market():
    days = tuple(f"2024-01-{i:02}" for i in range(1, 11))
    bars = [dict(date=d, open=100., high=100., low=100., close=100., volume=3000.)
            for d in days]
    return build_spot_universe(days, {"BTC": bars})


def test_capacity_retries_stop_at_target_or_new_signal():
    u = market()
    b = retry(u, np.ones(8), 35, start=2)
    np.testing.assert_allclose(b.fills[2:5, 0], 30)
    assert 9 < b.fills[5, 0] < 10 and not b.fills[6:].any()
    b = retry(u, np.r_[1., 1., np.zeros(6)], 35, start=2)
    np.testing.assert_allclose(b.fills[2:, 0], [30, 30, -30, -30, 0, 0, 0, 0])
    assert episodes(b, 2) == [slice(0, 4)]


def test_no_drift_rebalance_and_no_future_regime():
    b = retry(market(), np.full(8, .5), 35, start=2)
    assert list(np.flatnonzero(b.fills)) == [2, 3]
    c = np.arange(1., 160.)
    old = regimes(c, 100)
    c[120:] = .01
    new = regimes(c, 100)
    assert all(old[:22] == new[:22]) and new[22] == "decline"


def test_no_retry_through_gap_or_after_sale():
    from dataclasses import replace
    u = market()
    u.observed[3, 0] = False
    u.panel.volume[3, 0] = 0
    b = retry(replace(u, panel=replace(u.panel, observed=u.observed)), np.ones(8), 35, start=2)
    assert list(np.flatnonzero(b.fills)) == [2, 5, 6, 7]


def test_same_days_removed_and_cycles_partition_excess_growth():
    from mfsm_sim.bitcoin_branches import attribution
    # Use enough history for both trailing windows.
    days = tuple(f"{i:03d}" for i in range(108))
    bars = [dict(date=d, open=100., high=100., low=100., close=100., volume=3000.)
            for d in days]
    u = build_spot_universe(days, {"BTC": bars})
    b = retry(u, np.r_[1., 1., np.zeros(6)], 35, start=100)
    mix = retry(u, np.ones(8), 35, start=100)
    stats = attribution(u, b, mix, 100)
    assert stats["cycles"]["decline"]["log_gain"] == stats["log_gain"]
    assert all(x["growth"] == 0 for x in stats["without_top"])
