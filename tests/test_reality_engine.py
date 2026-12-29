"""Tests for the 2019–2026 Alternate-History Reality Engine, Panic Slippage & Overnight Gap Risk."""

from datetime import date, timedelta

import numpy as np
import pytest

from mfsm_sim.real_data import SpotMarketPanel
from mfsm_sim.reality_engine import (
    FrictionConfig,
    calibrate_reality_model,
    classify_market_regimes,
    compute_reality_diagnostics,
    generate_alternate_history,
    run_realistic_spot_backtest,
)
from mfsm_sim.structural_data import VolatilityRadarPanel


def _mock_crisis_panel(n_days: int = 320):
    rng = np.random.default_rng(123)
    symbols = ("SPY", "QQQ", "GLD", "BIL")
    dates = tuple(f"{2020 + i // 252:04d}-{(i % 252) // 21 + 1:02d}-{(i % 21) + 1:02d}" for i in range(n_days))
    rets = rng.normal(0.0005, 0.01, size=(n_days, 4))
    rets[:, 3] = 0.00015
    # Inject a sharp multi-day contagion crash with overnight gaps
    rets[150:160, :2] -= 0.035
    close = 100.0 * np.cumprod(1.0 + rets, axis=0)
    # Create explicit overnight gaps (open != prev_close)
    op = np.empty_like(close)
    op[0] = close[0]
    op[1:] = close[:-1] * (1.0 + 0.6 * rets[1:])
    hi = np.maximum(op, close) * 1.005
    lo = np.minimum(op, close) * 0.995
    panel = SpotMarketPanel(
        name="mock_crisis",
        symbols=symbols,
        dates=dates,
        close=close,
        raw_close=close,
        open=op,
        high=hi,
        low=lo,
        volume=rng.uniform(1e6, 3e6, size=(n_days, 4)),
    )
    vix = np.full(n_days, 18.0)
    vix[150:165] = 45.0
    vix3m = np.full(n_days, 20.0)
    vix3m[150:165] = 32.0
    radar = VolatilityRadarPanel(dates=dates, vix=vix, vix3m=vix3m)
    return panel, radar


def test_regime_labels_cannot_change_when_a_future_crash_is_added():
    panel, _ = _mock_crisis_panel()
    original = classify_market_regimes(panel, "SPY")
    panel.close[200:, 0] *= np.geomspace(1., .001, panel.n_days - 200)
    changed = classify_market_regimes(panel, "SPY")
    assert changed[:200] == original[:200]
    assert "CRISIS_PANIC" in original[150:160]


def test_flat_history_does_not_generate_fictitious_crises():
    panel, radar = _mock_crisis_panel()
    panel.close[:] = panel.open[:] = 100.
    model = calibrate_reality_model(panel, anchor_symbol="SPY", radar=radar)
    assert set(model.regime_labels) == {"CALM_BULL"}
    assert not model.regime_indices["CRISIS_PANIC"].size
    np.testing.assert_array_equal(model.transition_matrix[:, 0], 1.)
    _, _, labels = generate_alternate_history(model, n_days=60, seed=4)
    assert set(labels) == {"CALM_BULL"}


def test_extended_crypto_histories_keep_weekends_and_daily_dates():
    panel, _ = _mock_crisis_panel()
    model = calibrate_reality_model(panel, anchor_symbol="SPY", trading_days_per_year=365)
    sim, _, _ = generate_alternate_history(model, n_days=730, seed=8)
    days = [date.fromisoformat(d) for d in sim.dates]
    assert all(b - a == timedelta(days=1) for a, b in zip(days, days[1:]))


def test_misaligned_radar_is_rejected_at_calibration():
    panel, radar = _mock_crisis_panel()
    shifted = VolatilityRadarPanel(radar.dates[::-1], radar.vix, radar.vix3m)
    with pytest.raises(ValueError, match="radar"):
        calibrate_reality_model(panel, anchor_symbol="SPY", radar=shifted)


def test_alternate_history_is_deterministic_finite_and_preserves_gaps_and_radar():
    panel, radar = _mock_crisis_panel(320)
    model = calibrate_reality_model(panel, anchor_symbol="SPY", radar=radar, mean_block_length=10)
    p1, r1, reg1 = generate_alternate_history(model, n_days=260, seed=42)
    p2, r2, reg2 = generate_alternate_history(model, n_days=260, seed=42)
    assert np.allclose(p1.close, p2.close)
    assert np.allclose(p1.open, p2.open)
    assert r1 is not None and r2 is not None and np.allclose(r1.vix, r2.vix)
    assert reg1 == reg2
    assert np.all(p1.close > 0) and np.all(p1.high >= np.maximum(p1.open, p1.close) - 1e-9)
    assert np.all(p1.low <= np.minimum(p1.open, p1.close) + 1e-9)

    diag = compute_reality_diagnostics(p1, "SPY", ("SPY", "QQQ", "GLD"))
    assert diag["worst_overnight_gap"] < 0.0
    assert diag["max_drawdown"] < 0.0


def test_next_open_execution_absorbs_overnight_gap_and_panic_slippage_increases_cost():
    # Construct a tiny deterministic 100-day panel with a single -10% overnight gap on day 71
    n_days = 100
    symbols = ("SPY", "BIL")
    dates = tuple(f"2022-{(i // 28) % 12 + 1:02d}-{i % 28 + 1:02d}" for i in range(n_days))
    close = np.full((n_days, 2), 100.0)
    op = np.full((n_days, 2), 100.0)
    # Mild noise for baseline vol, then sudden -10% overnight gap on day 71
    rng = np.random.default_rng(1)
    for t in range(1, 71):
        step_r = rng.normal(0.0, 0.005)
        op[t, 0] = close[t - 1, 0]
        close[t, 0] = op[t, 0] * (1.0 + step_r)
    op[71, 0] = close[70, 0] * 0.90   # -10% overnight gap!
    close[71:, 0] = op[71, 0]         # Flat after the gap
    op[72:, 0] = op[71, 0]

    panel = SpotMarketPanel(
        name="gap_test", symbols=symbols, dates=dates, close=close, raw_close=close,
        open=op, high=np.maximum(op, close), low=np.minimum(op, close), volume=np.ones((n_days, 2)) * 1e6,
    )

    # Strategy holds SPY through day 69, then decides at close of day 70 to EXIT to BIL!
    w = np.zeros((n_days, 2))
    w[:70, 0] = 1.0
    w[70:, 1] = 1.0

    # Under ideal close execution, exiting at day 70 close dodges day 71's -10% gap
    res_close = run_realistic_spot_backtest(
        "close", panel, w,
        friction=FrictionConfig(base_fee_bps=0.0, base_spread_bps=0.0, panic_slippage_mult=0.0, execution_mode="close"),
        cash_col_index=1, eval_start_index=1,
    )
    # Under next_open execution, exiting at day 71 open MUST eat the -10% overnight gap!
    res_open = run_realistic_spot_backtest(
        "next_open", panel, w,
        friction=FrictionConfig(base_fee_bps=0.0, base_spread_bps=0.0, panic_slippage_mult=0.0, execution_mode="next_open"),
        cash_col_index=1, eval_start_index=1,
    )
    assert res_close.daily_returns[71] == pytest.approx(0.0, abs=1e-9)
    assert res_open.daily_returns[71] == pytest.approx(-0.10, abs=1e-6)

    # Panic slippage must strictly increase effective cost compared to zero-panic friction
    res_calm_cost = run_realistic_spot_backtest(
        "calm", panel, w,
        friction=FrictionConfig(base_fee_bps=10.0, base_spread_bps=5.0, panic_slippage_mult=0.0, execution_mode="next_open"),
        cash_col_index=1, eval_start_index=1,
    )
    res_panic_cost = run_realistic_spot_backtest(
        "panic", panel, w,
        friction=FrictionConfig(base_fee_bps=10.0, base_spread_bps=5.0, panic_slippage_mult=5.0, execution_mode="next_open"),
        cash_col_index=1, eval_start_index=1,
    )
    assert res_panic_cost.metrics["full"]["avg_effective_cost_bps"] >= res_calm_cost.metrics["full"]["avg_effective_cost_bps"]
    assert res_panic_cost.equity[-1] <= res_calm_cost.equity[-1]
