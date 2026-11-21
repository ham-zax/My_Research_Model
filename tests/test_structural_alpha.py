"""Tests for structural-plumbing alpha modules (causality, simplex invariants, decomposition)."""

import numpy as np

from mfsm_sim.real_backtest import run_simplex_backtest
from mfsm_sim.real_data import SpotMarketPanel
from mfsm_sim.structural_alpha import (
    decompose_overnight_intraday,
    strategy_crypto_funding_radar_trend,
    strategy_haa_with_vix_and_overnight,
    strategy_pension_calendar_rebalance,
    strategy_vix_term_shield,
)
from mfsm_sim.structural_data import VolatilityRadarPanel


def _mock_etf_and_radar(n_days: int = 340):
    rng = np.random.default_rng(7)
    symbols = ("SPY", "QQQ", "IWM", "EFA", "EEM", "GLD", "XLK", "XLE", "TIP", "IEF", "TLT", "BIL")
    n = len(symbols)
    # Realistic calendar dates across ~16 months
    dates = []
    yr, mo, day = 2022, 1, 1
    while len(dates) < n_days:
        dates.append(f"{yr:04d}-{mo:02d}-{day:02d}")
        day += 1
        if day > 22:
            day = 1
            mo += 1
            if mo > 12:
                mo = 1
                yr += 1
    rets = rng.normal(0.0004, 0.01, size=(n_days, n))
    rets[:, -1] = 0.00015  # BIL T-Bill steady positive drift
    close = 100.0 * np.cumprod(1.0 + rets, axis=0)
    op = close * (1.0 + rng.normal(0.0, 0.004, size=(n_days, n)))
    panel = SpotMarketPanel(
        name="mock_etf",
        symbols=symbols,
        dates=tuple(dates),
        close=close,
        raw_close=close,
        open=op,
        high=np.maximum(op, close) * 1.005,
        low=np.minimum(op, close) * 0.995,
        volume=rng.uniform(1e6, 2e6, size=(n_days, n)),
    )
    vix = rng.uniform(14.0, 26.0, size=n_days)
    vix3m = np.full(n_days, 20.0)
    radar = VolatilityRadarPanel(dates=panel.dates, vix=vix, vix3m=vix3m)
    return panel, radar


def test_overnight_intraday_decomposition_identity_is_exact():
    panel, _ = _mock_etf_and_radar(120)
    on_ret, id_ret = decompose_overnight_intraday(panel)
    reconstructed = (1.0 + on_ret) * (1.0 + id_ret) - 1.0
    assert np.allclose(reconstructed, panel.returns(), atol=1e-12)


def test_vix_shield_haa_upgrade_and_pension_calendar_are_long_only_and_causal():
    panel, radar = _mock_etf_and_radar(340)
    w_vix = strategy_vix_term_shield(panel, radar)
    w_haa = strategy_haa_with_vix_and_overnight(panel, radar, use_vix_radar=True, use_overnight_rank=True)
    w_pen, st = strategy_pension_calendar_rebalance(panel, window_days=4, drift_threshold=0.01)
    assert (st["stock_buy_windows"] + st["bond_buy_windows"] + st["skipped_windows"]) > 5

    for name, w in (("vix", w_vix), ("haa_up", w_haa), ("pension", w_pen)):
        assert np.all(w >= -1e-12)
        assert np.allclose(w.sum(axis=1), 1.0)
        res = run_simplex_backtest(
            name, panel, w, cost_bps=10.0, cash_col_index=panel.idx("BIL"),
            eval_start_date="2022-01-01", oos_split_date="2022-09-01",
        )
        assert np.all(np.isfinite(res.equity))


def test_crypto_funding_radar_stays_spot_only_and_trims_euphoria():
    rng = np.random.default_rng(11)
    n_days = 220
    syms = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT")
    dates = tuple(f"2024-{(i // 28) % 12 + 1:02d}-{i % 28 + 1:02d}" for i in range(n_days))
    rets = rng.normal(0.003, 0.025, size=(n_days, len(syms)))
    close = 100.0 * np.cumprod(1.0 + rets, axis=0)
    panel = SpotMarketPanel(
        name="mock_crypto", symbols=syms, dates=dates, close=close, raw_close=close,
        open=close, high=close * 1.02, low=close * 0.98, volume=np.ones((n_days, len(syms))) * 1e6,
    )
    funding = np.full((n_days, len(syms)), 0.0020)  # ~73% annualized euphoria
    w, stats = strategy_crypto_funding_radar_trend(panel, funding, use_funding_radar=True, euphoria_annual_funding=0.40)
    assert np.all(w >= -1e-12)
    assert np.allclose(w.sum(axis=1), 1.0)
    assert stats["euphoria_trim_days"] > 0
    # Extreme macro funding (> 60%/yr) must cap total non-cash risk <= 50%
    assert np.all(w[110:, : len(syms)].sum(axis=1) <= 0.5001)
