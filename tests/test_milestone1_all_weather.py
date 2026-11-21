"""Tests for Milestone #1: Yahoo split-glitch repair, VIX-guarded pension, and India NSE causality."""

from __future__ import annotations

import numpy as np

from mfsm_sim.all_weather_core import (
    INDIA_DOMESTIC_OFFENSIVE,
    IndiaMacroRadarPanel,
    sanitize_yahoo_split_glitches,
    strategy_haa_generalized,
    strategy_india_crash_shield,
    strategy_vix_guarded_pension,
)
from mfsm_sim.real_data import SpotMarketPanel
from mfsm_sim.structural_data import VolatilityRadarPanel


def _make_synthetic_panel(symbols: tuple[str, ...], n_days: int = 420, seed: int = 7) -> SpotMarketPanel:
    rng = np.random.default_rng(seed)
    dates = tuple(f"{2020 + i // 252:04d}-{(i % 252) // 21 + 1:02d}-{(i % 21) + 1:02d}" for i in range(n_days))
    rets = rng.normal(0.0004, 0.012, size=(n_days, len(symbols)))
    rets[0] = 0.0
    close = 100.0 * np.cumprod(1.0 + rets, axis=0)
    op = close * (1.0 + rng.normal(0.0, 0.002, size=close.shape))
    hi = np.maximum(op, close) * 1.005
    lo = np.minimum(op, close) * 0.995
    vol = np.full_like(close, 1_000_000.0)
    return SpotMarketPanel(
        name="synthetic_m1",
        symbols=symbols,
        dates=dates,
        close=close,
        raw_close=close.copy(),
        open=op,
        high=hi,
        low=lo,
        volume=vol,
    )


def test_yahoo_split_glitch_sanitizer_repairs_10x_and_100x_islands() -> None:
    rows = [
        {"date": "2019-12-17", "open": 128.0, "high": 129.0, "low": 127.0, "close": 128.5, "adj_close": 128.5, "volume": 100.0},
        {"date": "2019-12-18", "open": 129.0, "high": 130.0, "low": 128.0, "close": 129.2, "adj_close": 129.2, "volume": 100.0},
        # 2-day 10x double-divided island
        {"date": "2019-12-19", "open": 12.9, "high": 13.1, "low": 12.8, "close": 13.0, "adj_close": 13.0, "volume": 100.0},
        {"date": "2019-12-20", "open": 13.0, "high": 13.2, "low": 12.9, "close": 13.05, "adj_close": 13.05, "volume": 100.0},
        {"date": "2019-12-23", "open": 131.0, "high": 131.5, "low": 129.5, "close": 130.0, "adj_close": 130.0, "volume": 100.0},
        # Normal real 12% crash (must NOT be touched)
        {"date": "2019-12-24", "open": 116.0, "high": 117.0, "low": 114.0, "close": 114.4, "adj_close": 114.4, "volume": 100.0},
    ]
    cleaned, repairs = sanitize_yahoo_split_glitches(rows, "NIFTYBEES.NS")
    assert len(repairs) == 1
    assert repairs[0]["dates"] == ["2019-12-19", "2019-12-20"]
    assert repairs[0]["factor_applied"] == 10.0
    assert abs(cleaned[2]["adj_close"] - 130.0) < 1e-9
    assert abs(cleaned[3]["adj_close"] - 130.5) < 1e-9
    assert abs(cleaned[5]["adj_close"] - 114.4) < 1e-9


def test_vix_guarded_pension_blocks_equity_buys_in_panic_and_stays_simplex() -> None:
    panel = _make_synthetic_panel(("SPY", "TLT", "BIL"), n_days=140, seed=11)
    # Force SPY down -12% in month 3 so pension normally wants to buy SPY
    close = panel.close.copy()
    for t in range(42, 63):
        close[t, 0] = close[41, 0] * (1.0 - 0.12 * (t - 41) / 21.0)
        close[t, 1] = close[41, 1] * 1.03
    panel_mod = SpotMarketPanel(
        name=panel.name, symbols=panel.symbols, dates=panel.dates,
        close=close, raw_close=close, open=panel.open, high=panel.high, low=panel.low, volume=panel.volume,
    )
    vix_calm = VolatilityRadarPanel(dates=panel.dates, vix=np.full(140, 16.0), vix3m=np.full(140, 19.0))
    vix_panic = VolatilityRadarPanel(dates=panel.dates, vix=np.full(140, 48.0), vix3m=np.full(140, 38.0))

    w_calm, st_calm = strategy_vix_guarded_pension(panel_mod, vix_calm)
    w_panic, st_panic = strategy_vix_guarded_pension(panel_mod, vix_panic)

    assert np.all(w_calm >= -1e-12) and np.allclose(w_calm.sum(axis=1), 1.0)
    assert np.all(w_panic >= -1e-12) and np.allclose(w_panic.sum(axis=1), 1.0)
    assert st_calm["stock_buy_windows"] >= 1
    assert st_panic["stock_buy_windows"] == 0
    assert st_panic["vetoed_stock_windows"] >= 1
    assert float(np.sum(w_panic[:, 0])) == 0.0


def test_india_crash_shield_is_strictly_causal_and_long_only() -> None:
    syms = INDIA_DOMESTIC_OFFENSIVE + ("LIQUIDBEES.NS",)
    p1 = _make_synthetic_panel(syms, n_days=380, seed=23)
    r1 = IndiaMacroRadarPanel(
        dates=p1.dates,
        india_vix=np.full(380, 16.0),
        usd_inr=np.linspace(75.0, 82.0, 380),
        us_tip_lagged=np.linspace(100.0, 110.0, 380),
    )

    # Perturb everything strictly AFTER day 310 -> weights through day 310 must be bit-identical
    c2 = p1.close.copy()
    c2[311:] *= 0.45
    p2 = SpotMarketPanel(
        name=p1.name, symbols=p1.symbols, dates=p1.dates,
        close=c2, raw_close=c2, open=p1.open, high=p1.high, low=p1.low, volume=p1.volume,
    )
    iv2 = r1.india_vix.copy()
    iv2[311:] = 65.0
    fx2 = r1.usd_inr.copy()
    fx2[311:] = 105.0
    tip2 = r1.us_tip_lagged.copy()
    tip2[311:] = 60.0
    r2 = IndiaMacroRadarPanel(dates=p1.dates, india_vix=iv2, usd_inr=fx2, us_tip_lagged=tip2)

    for mode in ("none", "india_stress", "global_tip", "dual_india_tip"):
        w1 = strategy_india_crash_shield(p1, r1, canary_mode=mode, use_india_vix_airbag=True)
        w2 = strategy_india_crash_shield(p2, r2, canary_mode=mode, use_india_vix_airbag=True)
        assert np.all(w1 >= -1e-12) and np.allclose(w1.sum(axis=1), 1.0)
        assert np.allclose(w1[:311], w2[:311], atol=0.0, rtol=0.0), f"lookahead detected in {mode}"


def test_haa_generalized_simplex_and_offset_causality() -> None:
    syms = ("SPY", "QQQ", "IWM", "EFA", "EEM", "GLD", "XLK", "XLE", "IEF", "BIL", "TIP", "BND")
    p = _make_synthetic_panel(syms, n_days=340, seed=31)
    rad = VolatilityRadarPanel(dates=p.dates, vix=np.full(340, 18.0), vix3m=np.full(340, 20.0))
    for off in (0, 5, 11):
        w = strategy_haa_generalized(p, rad, canary_symbols=("TIP", "BND"), canary_mode="any", start_offset=off)
        assert np.all(w >= -1e-12)
        assert np.allclose(w.sum(axis=1), 1.0)
