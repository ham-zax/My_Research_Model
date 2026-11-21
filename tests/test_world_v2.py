"""Tests for Behavioral & Structural World Simulator v2 (all 5 forces + spot invariants)."""

from random import Random
import pytest

from mfsm_sim.world_v2 import (
    BehavioralLaw,
    REGIMES_V2,
    TwinLaw,
    initial_behavioral_state,
    run_spot_behavioral_episode,
    run_spot_twins_episode,
    sample_behavioral_law,
    sample_twin_law,
    simulate_coupled_twins,
    step_behavioral_world,
)


@pytest.mark.parametrize("regime", REGIMES_V2)
def test_all_five_regimes_are_deterministic_finite_and_spot_only(regime):
    law = sample_behavioral_law(regime, seed=7)
    r1 = run_spot_behavioral_episode(law, 7, lambda bars, cur: 0.5)
    r2 = run_spot_behavioral_episode(law, 7, lambda bars, cur: 0.5)
    assert r1["total_return"] == r2["total_return"]
    assert r1["max_drawdown"] == r2["max_drawdown"]
    assert r1["final_mark"] > 0.0
    assert r1["peak_mark"] >= r1["trough_mark"] > 0.0

    # Shorting or leveraged allocations must raise immediately
    for bad in (-0.1, 1.05, float("nan")):
        with pytest.raises(ValueError, match="spot-only allocation"):
            run_spot_behavioral_episode(law, 7, lambda bars, cur, b=bad: b)


def test_hype_wave_overshoots_value_then_unwinds_fomo_pool():
    law = sample_behavioral_law("HYPE_CYCLE", seed=3)
    rng = Random(42)
    st = initial_behavioral_state(law)
    max_stretch = 0.0
    ever_unwound = False
    for _ in range(law.ticks):
        st, bar = step_behavioral_world(st, law, rng)
        max_stretch = max(max_stretch, bar.mark / st.value - 1.0)
        ever_unwound |= st.fomo_unwinding
    assert max_stretch > 0.15
    assert ever_unwound


def test_two_scandals_look_similar_on_day1_but_diverge_over_horizon():
    # Identical Day-1 dump size on both scandal types
    pr = BehavioralLaw(
        regime="SCANDAL_PR_PANIC", ticks=90, scandal_tick=30, scandal_kind="pr_panic",
        scandal_day1_dump=95.0, scandal_value_hit=0.02, noise_scale=0.0, value_volatility=0.0,
    )
    fraud = BehavioralLaw(
        regime="SCANDAL_STRUCTURAL_FRAUD", ticks=90, scandal_tick=30, scandal_kind="structural_fraud",
        scandal_day1_dump=95.0, scandal_value_hit=0.38, scandal_drip_ticks=20, noise_scale=0.0, value_volatility=0.0,
    )
    res_pr = run_spot_behavioral_episode(pr, 1, lambda bars, cur: 0.0)
    res_fr = run_spot_behavioral_episode(fraud, 1, lambda bars, cur: 0.0)
    # Day 1 shock bars both drop sharply and emit headline_alert
    assert res_pr["bars"][30].headline_alert is True
    assert res_fr["bars"][30].headline_alert is True
    assert res_pr["bars"][30].mark < 92.0
    assert res_fr["bars"][30].mark < 92.0
    # By end of horizon, PR panic rebounds close to 98 while structural fraud collapses ~60s
    assert res_pr["final_mark"] > 95.0
    assert res_fr["final_mark"] < 72.0


def test_coupled_twins_enforce_simplex_and_separate_temporary_vs_permanent_decoupling():
    temp_law = TwinLaw(
        ticks=120, macro_vol=0.0, idio_vol=0.0, dislocation_tick=30,
        dislocation_asset=0, dislocation_size=0.15, decouple_permanent=False,
    )
    perm_law = TwinLaw(
        ticks=120, macro_vol=0.0, idio_vol=0.0, dislocation_tick=30,
        dislocation_asset=0, dislocation_size=0.15, decouple_permanent=True,
    )
    bars_temp = simulate_coupled_twins(temp_law, seed=1)
    bars_perm = simulate_coupled_twins(perm_law, seed=1)
    # Temporary dislocation heals back toward zero spread; permanent stays wide
    assert abs(bars_temp[-1].spread_log) < 0.01
    assert bars_perm[-1].spread_log < -0.13

    law = sample_twin_law(4)
    res = run_spot_twins_episode(law, 4, lambda b: (0.4, 0.4, 0.2))
    assert res["max_drawdown"] <= 0.0
    with pytest.raises(ValueError, match="unit simplex"):
        run_spot_twins_episode(law, 4, lambda b: (1.2, -0.2, 0.0))


def test_crowd_trap_separates_bear_trap_reclaim_from_genuine_breakdown():
    bear = BehavioralLaw(
        regime="CROWD_TRAP", ticks=80, trap_tick=30, trap_kind="bear_trap",
        stop_cluster_units=80.0, noise_scale=0.0, value_volatility=0.0,
    )
    brk = BehavioralLaw(
        regime="CROWD_TRAP", ticks=80, trap_tick=30, trap_kind="genuine_breakdown",
        stop_cluster_units=80.0, noise_scale=0.0, value_volatility=0.0,
    )
    r_bear = run_spot_behavioral_episode(bear, 1, lambda bars, cur: 0.0)
    r_brk = run_spot_behavioral_episode(brk, 1, lambda bars, cur: 0.0)
    assert r_bear["final_mark"] > 97.0
    assert r_brk["final_mark"] < 90.0

