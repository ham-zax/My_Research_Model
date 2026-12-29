import numpy as np
import pytest

from mfsm_sim.bitcoin_bands import staged
from mfsm_sim.bitcoin_branches import retry
from mfsm_sim.spot_replay import build_spot_universe


def account(prices, *, volume=1e6, exit_at=None):
    days = tuple(f"{i:02}" for i in range(len(prices)))
    bars = [dict(date=d, open=p, high=p, low=p, close=p, volume=volume if i == 4 else 1e6)
            for i, (d, p) in enumerate(zip(days, prices))]
    u = build_spot_universe(days, {"BTC": bars})
    w = np.full(len(days)-2, .25)
    if exit_at is not None:
        w[exit_at-2:] = 0
    return retry(u, w, 0, start=2, trim_band=(.40, .30))


def test_trim_is_delayed_and_does_not_buy_after_gap():
    prices = [100, 100, 100, 300, 300, 300, 300, 300]
    b = account(prices)
    np.testing.assert_allclose(b.fills[:, 0], [0, 0, 25, 0, 0, -10, 0, 0])
    assert b.cash[-1]/b.equity[-1] == pytest.approx(.7)
    assert not account(prices[:5]+[70]*3).fills[3:].any()


def test_partial_trim_retries_unless_overridden():
    prices = [100]*3+[300]*5
    np.testing.assert_allclose(account(prices, volume=100).fills[5:, 0], [-1, -9, 0])
    np.testing.assert_allclose(account(prices, volume=100, exit_at=6).fills[5:, 0], [-1, -24, 0])


def test_stages_reset_on_missing_close_and_cut_without_waiting():
    c = np.arange(1., 24.)
    observed = np.ones(len(c), bool)
    observed[10] = False
    targets = np.r_[0., np.full(10, .25), 0., 0.]
    w = staged(c, observed, 10, targets)
    np.testing.assert_allclose(w*12, [0, 0, 0, 0, 0, 1, 1, 1, 2, 2, 2, 0, 0])
    c[14:] = 1
    new = staged(c, observed, 10, targets)
    np.testing.assert_equal(w[:6], new[:6])
    assert new[8] == pytest.approx(1/12)
