import numpy as np
import pytest

from mfsm_sim.bitcoin_transitions import downside, match, signals


def test_confirmation_and_delay():
    c = np.ones(230)
    c[210:220] = 2
    v = np.ones_like(c)
    v[211] = v[214] = 2
    out = signals(c, v, 205)
    assert out["original"][7] == 1
    assert np.flatnonzero(out["confirm"])[0] == 11
    assert out["confirm"][17] == 0
    assert np.array_equal(out["quarter"], out["original"]*.25)
    c[216:] = 9
    v[216:] = 4
    for name, w in signals(c, v, 205).items():
        np.testing.assert_array_equal(w[:13], out[name][:13])


def test_exit_then_wait_for_high():
    c = np.r_[np.linspace(10, 100, 210), 85., 86., 87., 88., 89., 90., 91., 92., 93.]
    out = signals(c, np.ones_like(c), 205)
    assert out["half"][7] > 0
    assert out["stress_exit"][6] > 0
    assert not out["stress_exit"][7:13].any()
    assert out["stress_exit"][13] > 0


def test_downside_includes_positive_days_as_zero_and_clamps_match():
    assert downside(np.array([-.1, .5])) == pytest.approx(.1*np.sqrt(365/2))
    def passive(w):
        return {"downside": .5*w}
    assert match(passive, .2) == pytest.approx(.4, abs=.001)
    assert match(passive, .6) == 1
