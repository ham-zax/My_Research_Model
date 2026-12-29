"""Tests for the real-market spot-only backtester, PCA stress, and long-only invariants."""

from datetime import date, timedelta

import numpy as np
import pytest

from mfsm_sim.real_backtest import run_simplex_backtest
from mfsm_sim.real_data import SpotMarketPanel
from mfsm_sim.real_strategies import (
    blend_strategies,
    compute_pca_residual_stress,
    strategy_dual_momentum_gtaa,
    strategy_haa_canary_momentum,
)


def _synthetic_panel(n_days: int = 420) -> SpotMarketPanel:
    rng = np.random.default_rng(42)
    symbols = ("SPY", "QQQ", "IWM", "EFA", "EEM", "GLD", "XLK", "XLE", "TIP", "IEF", "SHY")
    n = len(symbols)
    dates = tuple((date(2020, 1, 1) + timedelta(days=i)).isoformat() for i in range(n_days))
    # Distinct deterministic trends + realistic noise
    drifts = np.array([0.0005, 0.0007, 0.0003, 0.0002, -0.0001, 0.0004, 0.0006, 0.0002, 0.0001, 0.0001, 0.00005])
    vols = np.array([0.01, 0.013, 0.012, 0.01, 0.012, 0.009, 0.013, 0.014, 0.004, 0.004, 0.001])
    rets = rng.normal(drifts, vols, size=(n_days, n))
    # Inject a sharp crash around day 300
    rets[295:305, :8] -= 0.025
    rets[295:305, 8] -= 0.015  # TIP canary drops too
    close = 100.0 * np.cumprod(1.0 + rets, axis=0)
    vol = rng.uniform(1e6, 5e6, size=(n_days, n))
    return SpotMarketPanel(
        name="synthetic_real_test",
        symbols=symbols,
        dates=dates,
        close=close,
        raw_close=close,
        open=close,
        high=close * 1.01,
        low=close * 0.99,
        volume=vol,
    )


def test_simplex_backtest_enforces_long_only_and_strict_1day_lag():
    panel = _synthetic_panel(100)
    # Reject negative weights (shorting)
    bad_w = np.zeros((100, panel.n_assets))
    bad_w[:, 0] = 1.2
    bad_w[:, 1] = -0.2
    with pytest.raises(ValueError, match="shorting is forbidden"):
        run_simplex_backtest("bad_short", panel, bad_w)

    # Reject weights not summing to 1.0 (leverage)
    lev_w = np.zeros((100, panel.n_assets))
    lev_w[:, 0] = 1.5
    with pytest.raises(ValueError, match="sum to 1.0"):
        run_simplex_backtest("bad_lev", panel, lev_w)

    # Verify exact 1-day lag: changing day t's weight must NOT affect day t's return, only t+1!
    w1 = np.zeros((100, panel.n_assets))
    w1[:, panel.idx("SHY")] = 1.0
    w2 = w1.copy()
    w2[50, panel.idx("SHY")] = 0.0
    w2[50, panel.idx("SPY")] = 1.0
    r1 = run_simplex_backtest("base", panel, w1, cost_bps=0.0, cash_col_index=panel.idx("SHY"))
    r2 = run_simplex_backtest("shifted", panel, w2, cost_bps=0.0, cash_col_index=panel.idx("SHY"))
    assert np.allclose(r1.daily_returns[:51], r2.daily_returns[:51])
    assert r2.daily_returns[51] == pytest.approx(panel.returns()[51, panel.idx("SPY")])


def test_pca_residual_stress_is_strictly_causal():
    panel = _synthetic_panel(360)
    rets = panel.returns()
    s1, f1 = compute_pca_residual_stress(rets, list(range(8)), window=60, min_history=100)
    # Perturb the future wildly after day 250; days <= 250 must remain bit-for-bit identical.
    rets_future = rets.copy()
    rets_future[251:] *= 10.0
    s2, f2 = compute_pca_residual_stress(rets_future, list(range(8)), window=60, min_history=100)
    assert np.allclose(s1[:251], s2[:251])
    assert np.array_equal(f1[:251], f2[:251])


def test_haa_and_gtaa_strategies_stay_on_spot_simplex_and_blend_cleanly():
    panel = _synthetic_panel(400)
    w_haa = strategy_haa_canary_momentum(panel, top_n=3, stagger_days=5, pca_stress_cut=0.35)
    w_gtaa = strategy_dual_momentum_gtaa(
        panel,
        risk_symbols=("SPY", "QQQ", "IWM", "EFA", "EEM", "GLD", "XLK", "XLE"),
        cash_symbol="SHY",
        top_n=3,
    )
    w_blend = blend_strategies([w_haa, w_gtaa], [0.5, 0.5])
    for name, w in (("haa", w_haa), ("gtaa", w_gtaa), ("blend", w_blend)):
        assert np.all(w >= -1e-12)
        assert np.allclose(w.sum(axis=1), 1.0)
        res = run_simplex_backtest(
            name, panel, w, cost_bps=10.0, cash_col_index=panel.idx("SHY"),
            eval_start_date="2020-01-01", oos_split_date="2020-06-01",
        )
        assert np.all(np.isfinite(res.equity))
        assert res.metrics["full"]["days"] > 100
