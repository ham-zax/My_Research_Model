"""Synthetic controls for selection luck and concentrated profits."""
from dataclasses import replace

import numpy as np
import pytest

from mfsm_sim.spot_audit import audit_trials
from mfsm_sim.spot_replay import build_spot_universe, run_spot_replay
from mfsm_sim.reality_engine import FrictionConfig


def books(path):
    dates = tuple(f"2020-01-{i+1:02d}" for i in range(len(path)))
    rows = [dict(date=d, open=v, close=v, high=v, low=v, volume=1e6)
            for d, v in zip(dates, path)]
    market = build_spot_universe(dates, {"A": rows})
    def replay(fraction):
        return run_spot_replay(
            market, np.tile([fraction, 1-fraction], (len(path), 1)),
            initial_cash=100, participation=.1,
            friction=FrictionConfig(base_fee_bps=0, base_spread_bps=0),
        )
    return replay(0), replay(.5), replay(1)


def audit(trials, base, **opts):
    return audit_trials(trials, base, calibration_start="2020-01-05",
                        evaluation_start="2020-01-11", block_days=2, **opts)


def test_holdout_cannot_select_and_a_lucky_rally_cannot_hide():
    for end in (1, 100):
        cash, half, full = books([10]*4 + list(range(11, 17)) + [end]*10)
        report = audit({"full": full, "half": half}, cash)
        assert report["selected"] == "full"
        assert report["counts"] == {"fit": 4, "calibration": 6, "evaluation": 10}
        assert report["evaluation_return"] == pytest.approx(end/16 - 1)
        if end == 1:
            assert report["evaluation_rank"] == 2 and report["loses_to_benchmark"]
        else:
            assert report["without_best_3_runs"] == pytest.approx(0)
            assert report["depends_on_best_runs"]


def test_paired_blocks_and_all_trials_correct_for_search():
    cash, half, full = books([10]*4 + list(range(11, 17)) + [15, 17]*5)
    trials = {"full": full, "half": half, "flat": cash}
    r = audit(trials, cash, seed=10)
    assert r == audit(trials, cash, seed=10)
    assert r["family_p"] >= r["single_p"] > 0
    assert r["trials"] == 3
    flat = audit({"cash": cash}, cash)
    assert flat["family_p"] == 1 and flat["mean_excess_interval"] == [0, 0]
    with pytest.raises(ValueError):
        audit({"misaligned": replace(full, dates=full.dates[::-1])}, cash)
    with pytest.raises(ValueError):
        audit_trials(trials, cash, calibration_start="2020-01-12",
                     evaluation_start="2020-01-11", block_days=2)



def test_synthetic_preflight_exercises_each_failure_mode():
    from mfsm_sim.spot_audit import synthetic_preflight

    results = synthetic_preflight()
    assert results["frozen_bankruptcy"]["failed_exits"] > 0
    assert results["frozen_bankruptcy"]["evaluation_return"] == -1
    assert results["thin_market"]["partial_fills"] > 0
    assert results["overnight_gap"]["evaluation_drawdown"] < -.5
    assert results["whipsaw"]["evaluation_return"] < 0
    assert results["one_rally"]["depends_on_best_runs"]
    assert all(r["trials"] == 3 for r in results.values())


def test_noisy_alternative_increases_the_family_penalty():
    cash, _, winner = books([10]*4 + list(range(11, 17)) + list(range(17, 27)))
    _, _, other = books([10]*10 + [5, 20, 6, 9, 12, 5, 8, 6, 7, 12])
    result = audit({"winner": winner, "noisy": other}, cash)
    assert result["selected"] == "winner"
    assert result["family_p"] > result["single_p"]
    stale = winner.stale_value.copy()
    stale[9] = 1
    with pytest.raises(ValueError, match="unresolved"):
        audit({"stale": replace(winner, stale_value=stale)}, cash)
