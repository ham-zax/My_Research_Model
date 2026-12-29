import numpy as np
import pytest
from mfsm_sim.bitcoin_test import DATES, START, plan, prepare, replay, shifted, sharpe, summary


def rows():
    return [dict(date=d, open=i+1, high=i+2, low=i+1, close=i+2, volume=1e6)
            for i, d in enumerate(DATES)]


def test_calendar_and_delay():
    assert len(DATES)-START == 2830
    c = np.ones(len(DATES))
    c[START] = 2
    assert list(plan(c)[:4]) == [0, 0, 1, 0]
    with pytest.raises(ValueError):
        prepare(rows()[:-29])
    r = rows()
    r[START]["volume"] = 0
    u = prepare(r)
    assert u.panel.close[START, 0] == u.panel.close[START-1, 0]
    assert not replay(u, np.ones(2830), 35).fills.any()


def test_batch_matches_ledger():
    r = rows()
    r[500]["volume"] = 0
    r[600]["volume"] = 1
    u = prepare(r)
    w = np.repeat(np.random.default_rng(2).integers(0, 4, 283), 10)/3
    offsets = np.array([0, 60, 590, 2770])
    results = []
    for n in offsets:
        b = replay(u, np.roll(w, n), 35)
        assert not b.fills[:START].any()
        results.append(sharpe(b.daily_returns[START:]))
    np.testing.assert_allclose(shifted(u, w, offsets), results, atol=1e-10)
    b = replay(u, np.full(2830, .5), 35, every=30)
    assert b.fees.sum() > 0 and np.all(np.flatnonzero(b.fills) % 30 == START % 30)
    assert summary(np.array([-.5, 0., 1., -.2]))["underwater_days"] == 2


def test_traded_minutes_only_and_bad_prints():
    from mfsm_sim.bitcoin_test import aggregate
    lines = [b"1325376000,0,0,0,0,0", b"1325376060,2,4,1,3,4",
             b"1325376120,3,5,2,4,5"]
    bars, gaps = aggregate(lines)
    assert not gaps
    assert bars == [dict(date="2012-01-01", open=2, high=5, low=1, close=4, volume=9)]
    with pytest.raises(ValueError):
        aggregate(lines + lines)
    with pytest.raises(ValueError):
        aggregate([b"1325376000,2,2,2,3,1"])


def test_changes_only_and_missing_signal_does_not_force_exit():
    r = rows()
    r[START+1]["volume"] = 0
    weights = np.full(2830, .5)
    weights[3:] = 0
    b = replay(prepare(r), weights, 35)
    assert list(np.flatnonzero(b.fills)) == [START]
    assert b.fees.sum() == pytest.approx(17.5)
