"""Negative controls for inference, separate from end-to-end strategy tests."""
import numpy as np
import pytest

from mfsm_sim.luck_audit import scenarios
from mfsm_sim.strategy_lab import family_test


def test_short_or_flat_is_not_evidence():
    for x in (np.ones((1, 720))*.0001, np.zeros((1, 720)), np.arange(126.)[None]):
        r = family_test(x, x*0, 0, block=63, draws=99)
        assert r["flat_spread"] or r["insufficient_history"]
        assert r["family_p"] == r["single_p"] == 1.
    with pytest.raises(ValueError):
        family_test(x, x[0], 0)


def test_perfect_consistency_has_finite_resolution_even_after_many_attempts():
    x = np.random.default_rng(12).uniform(.0001, .001, (1, 900))
    r = family_test(x, x*0, 0, block=63, draws=19999)
    assert r["sign_blocks"] == 14
    assert r["single_p"] == r["family_p"] == 1/16384
    assert r["family_p"] + 999*r["single_p"] < .1


def test_shared_flips_preserve_identical_ideas_and_count_ties():
    x = np.tile(np.random.default_rng(40).normal(size=720), (3, 1))
    r = family_test(x, x*0, 2)
    assert r["family_p"] == r["single_p"] == r["best_trial_family_p"]
    y = np.zeros((1, 720))
    y[0, 70] = .1
    assert family_test(y, y*0, 0)["sign_family_p"] == .5


def test_agreement_blocks_false_alarms_without_changing_bootstrap():
    # Negative controls use a separate calibration seed from the reported audit.
    rng = np.random.default_rng(812)
    blocked = set()
    for _ in range(80):
        for name, x, block in scenarios(rng):
            if name not in ("clustered", "persistent"):
                continue
            r = family_test(x, x*0, 0, block=block, seed=42)
            assert r["family_p"] >= r["bootstrap_family_p"]
            if r["bootstrap_family_p"] <= .1 < r["family_p"]:
                blocked.add(name)
    assert blocked == {"clustered", "persistent"}
