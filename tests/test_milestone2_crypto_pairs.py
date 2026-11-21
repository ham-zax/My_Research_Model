"""Tests for Milestone #2: Slow-In / Fast-Exit Crypto Cycle, Euphoria Exit & Copula Pair-Rotator."""

from __future__ import annotations

import numpy as np

from mfsm_sim.crypto_cycle_and_pairs import (
    CryptoCycleConfig,
    strategy_copula_pair_rotator,
    strategy_crypto_low_turnover_cycle,
    strategy_static_pair_50_50,
)
from mfsm_sim.real_backtest import run_simplex_backtest
from mfsm_sim.real_data import SpotMarketPanel


def _make_panel(symbols: tuple[str, ...], n_days: int = 360, seed: int = 19) -> SpotMarketPanel:
    rng = np.random.default_rng(seed)
    dates = tuple(f"{2022 + i // 365:04d}-{(i % 365) // 31 + 1:02d}-{(i % 31) + 1:02d}" for i in range(n_days))
    rets = rng.normal(0.0005, 0.025, size=(n_days, len(symbols)))
    rets[0] = 0.0
    close = 100.0 * np.cumprod(1.0 + rets, axis=0)
    return SpotMarketPanel(
        name="synthetic_m2",
        symbols=symbols,
        dates=dates,
        close=close,
        raw_close=close.copy(),
        open=close.copy(),
        high=close * 1.02,
        low=close * 0.98,
        volume=np.full_like(close, 1_000_000.0),
    )


def test_crypto_cycle_is_strictly_causal_fast_exits_and_peels_euphoria() -> None:
    syms = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT")
    p1 = _make_panel(syms, n_days=340, seed=42)
    c1 = p1.close.copy()
    # Clean bull trend on SOL -> parabolic climax -> sharp crash below SMA100
    for t in range(120, 220):
        c1[t, 2] = c1[119, 2] * (1.0 + 0.008 * (t - 119))
    for t in range(220, 260):
        c1[t, 2] = c1[219, 2] * (1.0 + 0.045 * (t - 219))
    for t in range(260, 310):
        c1[t, 2] = c1[259, 2] * max(0.25, 1.0 - 0.03 * (t - 259))
    p1 = SpotMarketPanel(
        name=p1.name, symbols=p1.symbols, dates=p1.dates,
        close=c1, raw_close=c1, open=c1, high=c1 * 1.02, low=c1 * 0.98, volume=p1.volume,
    )
    f1 = np.zeros((p1.n_days, p1.n_assets), dtype=float)
    f1[240:265, 2] = 0.0020  # ~73%/yr funding spike

    # Perturb everything strictly after day 255 -> weights through day 255 must be bit-identical
    c2 = c1.copy()
    c2[256:] *= 0.35
    p2 = SpotMarketPanel(
        name=p1.name, symbols=p1.symbols, dates=p1.dates,
        close=c2, raw_close=c2, open=c2, high=c2 * 1.02, low=c2 * 0.98, volume=p1.volume,
    )
    f2 = f1.copy()
    f2[256:] = -0.005

    cfg = CryptoCycleConfig(rebalance_every=21, n_tranches=3, fast_exit_sma_mult=0.98, use_btc_canary=True, use_euphoria_exit=True)
    w1, st1 = strategy_crypto_low_turnover_cycle(p1, f1, cfg)
    w2, _ = strategy_crypto_low_turnover_cycle(p2, f2, cfg)

    assert np.all(w1 >= -1e-12) and np.allclose(w1.sum(axis=1), 1.0)
    assert np.allclose(w1[:256], w2[:256], atol=0.0, rtol=0.0), "lookahead detected in crypto cycle"
    assert st1["n_tranches"] == 3
    assert st1["euphoria_trim_triggers"] >= 1
    assert st1["fast_daily_exits"] >= 1


def test_organic_drift_produces_zero_phantom_turnover_between_rebalances() -> None:
    syms = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
    p = _make_panel(syms, n_days=260, seed=99)
    w50 = strategy_static_pair_50_50(p, "BTCUSDT", "ETHUSDT", cash_symbol=None, rebalance_every=30)
    bt = run_simplex_backtest("drift_check", p, w50, cost_bps=15.0, trading_days_per_year=365, eval_start_date=p.dates[0])
    # Between rebalance dates (t % 30 != 0), turnover must be strictly ~0 (zero phantom daily churn)
    non_reb_days = [t + 1 for t in range(1, p.n_days - 1) if (t % 30) != 0]
    assert float(np.max(bt.turnover[non_reb_days])) < 1e-9


def test_copula_pair_rotator_causality_breakup_guard_and_vol_gate() -> None:
    syms = ("NVDA", "AMD", "BIL")
    n_days = 360
    dates = tuple(f"{2022 + i // 252:04d}-{(i % 252) // 21 + 1:02d}-{(i % 21) + 1:02d}" for i in range(n_days))
    close = np.ones((n_days, 3), dtype=float) * 100.0
    for t in range(1, n_days):
        close[t, 0] = close[t - 1, 0] * (1.0015 if t < 200 else 1.0045)
        close[t, 1] = close[t - 1, 1] * (1.0015 if t < 200 else 0.9990)
        close[t, 2] = close[t - 1, 2] * 1.0001
    p1 = SpotMarketPanel(
        name="twins_breakup", symbols=syms, dates=dates,
        close=close, raw_close=close, open=close, high=close * 1.01, low=close * 0.99,
        volume=np.ones_like(close) * 1e6,
    )

    c2 = close.copy()
    c2[261:, 0] *= 0.40
    p2 = SpotMarketPanel(
        name="twins_breakup2", symbols=syms, dates=dates,
        close=c2, raw_close=c2, open=c2, high=c2 * 1.01, low=c2 * 0.99,
        volume=np.ones_like(close) * 1e6,
    )

    w1, st1 = strategy_copula_pair_rotator(
        p1, "NVDA", "AMD", cash_symbol="BIL", use_macro_cash_valve=True,
        cash_valve_min_ann_vol=0.35, use_breakup_guard=True,
    )
    w2, _ = strategy_copula_pair_rotator(
        p2, "NVDA", "AMD", cash_symbol="BIL", use_macro_cash_valve=True,
        cash_valve_min_ann_vol=0.35, use_breakup_guard=True,
    )

    assert np.all(w1 >= -1e-12) and np.allclose(w1.sum(axis=1), 1.0)
    assert np.allclose(w1[:261], w2[:261], atol=0.0, rtol=0.0), "lookahead detected in copula pair rotator"
    assert st1["breakup_guard_days"] > 0
    assert st1["cash_valve_vol_skipped"] > 0  # Low-vol synthetic path skips price-trend cash valve
    assert float(np.mean(w1[300:, 0])) > float(np.mean(w1[300:, 1]))
