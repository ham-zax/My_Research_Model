"""2019–2026 Alternate-History Reality Engine with Panic Slippage & Overnight Gap Risk.

Calibrates directly to real cached multi-asset historical data (US ETFs + VIX/VIX3M
from 2019–Nov 2026; Binance Spot Crypto from 2020–Nov 2026) and generates realistic
alternate timelines via Markov-switching contiguous cross-asset block bootstrap:

  - Preserves real fat tails (skewness & excess kurtosis), volatility storms,
    real overnight gaps, intraday ranges, and cross-asset crash contagion.
  - Adds harsh real-world execution friction:
      1. Next-open execution (overnight gap risk: stops & exits cannot escape gaps).
      2. Volatility-linked panic slippage (spread & impact widen sharply during panics).
  - Strictly enforces long-only spot cash execution (no shorting, no leverage).
"""

from __future__ import annotations

from dataclasses import dataclass
from math import sqrt
import numpy as np

from .real_backtest import BacktestResult, compute_metrics
from .real_data import SpotMarketPanel
from .structural_alpha import decompose_overnight_intraday
from .structural_data import VolatilityRadarPanel


REALITY_REGIMES = ("CALM_BULL", "MELT_UP_MANIA", "SLOW_BEAR_GRIND", "CRISIS_PANIC")


@dataclass(frozen=True)
class FrictionConfig:
    """Harsh real-world spot execution friction model."""

    base_fee_bps: float = 10.0           # Exchange / broker commission (one-way)
    base_spread_bps: float = 4.0         # Normal half-spread + impact (one-way)
    panic_slippage_mult: float = 3.5     # Extra spread scaling when short vol > baseline vol
    max_panic_multiplier: float = 8.0    # Cap on spread blowout during extreme crashes
    execution_mode: str = "next_open"    # "next_open" (overnight gap risk) | "close"

    def __post_init__(self) -> None:
        if self.execution_mode not in ("next_open", "close"):
            raise ValueError("execution_mode must be 'next_open' or 'close'")
        if self.base_fee_bps < 0 or self.base_spread_bps < 0 or self.panic_slippage_mult < 0:
            raise ValueError("friction parameters must be nonnegative")


@dataclass(frozen=True)
class CalibratedRealityModel:
    """Empirical regime-switching block generator calibrated to a real SpotMarketPanel."""

    name: str
    panel: SpotMarketPanel
    radar: VolatilityRadarPanel | None
    anchor_symbol: str
    trading_days_per_year: int
    regime_labels: tuple[str, ...]
    transition_matrix: np.ndarray        # (4, 4) Markov transition probabilities
    regime_indices: dict[str, np.ndarray]
    mean_block_length: int
    overnight_returns: np.ndarray        # (T, N) exact dividend-clean overnight returns
    intraday_returns: np.ndarray         # (T, N) exact intraday open->close returns
    high_over_open: np.ndarray           # (T, N) high / open ratio (>= 1)
    low_over_open: np.ndarray            # (T, N) low / open ratio (<= 1)
    taker_buy_share: np.ndarray | None   # (T, N) taker_buy_volume / volume in [0, 1]


def slice_panel_from_date(
    panel: SpotMarketPanel,
    start_date: str,
    radar: VolatilityRadarPanel | None = None,
) -> tuple[SpotMarketPanel, VolatilityRadarPanel | None]:
    """Slice a real panel (and optional VIX radar) cleanly from ``start_date`` onward."""
    idx = [i for i, d in enumerate(panel.dates) if d >= start_date]
    if len(idx) < 120:
        raise ValueError(f"insufficient rows on or after {start_date}: {len(idx)}")
    sl = slice(idx[0], idx[-1] + 1)
    sub_panel = SpotMarketPanel(
        name=f"{panel.name}_from_{start_date}",
        symbols=panel.symbols,
        dates=panel.dates[sl],
        close=panel.close[sl].copy(),
        raw_close=panel.raw_close[sl].copy(),
        open=panel.open[sl].copy(),
        high=panel.high[sl].copy(),
        low=panel.low[sl].copy(),
        volume=panel.volume[sl].copy(),
        taker_buy_volume=(
            panel.taker_buy_volume[sl].copy() if panel.taker_buy_volume is not None else None
        ),
    )
    sub_radar = None
    if radar is not None:
        sub_radar = VolatilityRadarPanel(
            dates=radar.dates[sl],
            vix=radar.vix[sl].copy(),
            vix3m=radar.vix3m[sl].copy(),
        )
    return sub_panel, sub_radar


def classify_market_regimes(
    panel: SpotMarketPanel,
    anchor_symbol: str,
    trading_days_per_year: int = 252,
) -> tuple[str, ...]:
    """Classify each historical day into one of 4 economic regimes using trailing stats."""
    a_idx = panel.idx(anchor_symbol)
    rets = panel.returns()[:, a_idx]
    close = panel.close[:, a_idx]
    t_len = panel.n_days

    vol21 = np.zeros(t_len, dtype=float)
    ret21 = np.zeros(t_len, dtype=float)
    dd63 = np.zeros(t_len, dtype=float)
    for t in range(1, t_len):
        s21 = max(1, t - 20)
        vol21[t] = float(np.std(rets[s21 : t + 1], ddof=0) * sqrt(trading_days_per_year))
        ret21[t] = float(close[t] / close[max(0, t - 21)] - 1.0)
        peak63 = float(np.max(close[max(0, t - 62) : t + 1]))
        dd63[t] = float(close[t] / max(1e-9, peak63) - 1.0)

    # Asset-class adaptive thresholds (works cleanly for both US equities and high-vol crypto)
    vol_panic = float(np.quantile(vol21[21:], 0.88))
    ret_mania = float(np.quantile(ret21[21:], 0.80))
    dd_panic = float(np.quantile(dd63[21:], 0.10))
    dd_bear = float(np.quantile(dd63[21:], 0.30))

    labels: list[str] = []
    for t in range(t_len):
        if t < 21:
            labels.append("CALM_BULL")
        elif vol21[t] >= vol_panic or dd63[t] <= dd_panic:
            labels.append("CRISIS_PANIC")
        elif ret21[t] >= ret_mania and dd63[t] > dd_bear:
            labels.append("MELT_UP_MANIA")
        elif ret21[t] < -0.015 or dd63[t] <= dd_bear:
            labels.append("SLOW_BEAR_GRIND")
        else:
            labels.append("CALM_BULL")
    return tuple(labels)


def calibrate_reality_model(
    panel: SpotMarketPanel,
    *,
    anchor_symbol: str,
    radar: VolatilityRadarPanel | None = None,
    trading_days_per_year: int = 252,
    mean_block_length: int = 15,
) -> CalibratedRealityModel:
    """Calibrate Markov regime transitions & block pools directly from real market data."""
    labels = classify_market_regimes(panel, anchor_symbol, trading_days_per_year)
    name_to_id = {r: i for i, r in enumerate(REALITY_REGIMES)}

    # Estimate Markov transition matrix with mild Laplace smoothing so all regimes stay reachable
    counts = np.full((4, 4), 0.5, dtype=float)
    for t in range(21, len(labels) - 1):
        i = name_to_id[labels[t]]
        j = name_to_id[labels[t + 1]]
        counts[i, j] += 1.0
    trans = counts / counts.sum(axis=1, keepdims=True)

    # Valid start indices per regime (exclude index 0 which has zero return)
    regime_indices: dict[str, np.ndarray] = {}
    for reg in REALITY_REGIMES:
        idxs = np.array([t for t in range(1, panel.n_days) if labels[t] == reg], dtype=int)
        if len(idxs) == 0:
            idxs = np.arange(1, panel.n_days, dtype=int)
        regime_indices[reg] = idxs

    on_ret, id_ret = decompose_overnight_intraday(panel)
    hi_over_o = np.maximum(1.0, panel.high / np.maximum(1e-9, panel.open))
    lo_over_o = np.minimum(1.0, panel.low / np.maximum(1e-9, panel.open))
    tb_share = (
        np.clip(panel.taker_buy_volume / np.maximum(1e-9, panel.volume), 0.0, 1.0)
        if panel.taker_buy_volume is not None
        else None
    )

    return CalibratedRealityModel(
        name=panel.name,
        panel=panel,
        radar=radar,
        anchor_symbol=anchor_symbol,
        trading_days_per_year=trading_days_per_year,
        regime_labels=labels,
        transition_matrix=trans,
        regime_indices=regime_indices,
        mean_block_length=mean_block_length,
        overnight_returns=on_ret,
        intraday_returns=id_ret,
        high_over_open=hi_over_o,
        low_over_open=lo_over_o,
        taker_buy_share=tb_share,
    )


def generate_alternate_history(
    model: CalibratedRealityModel,
    n_days: int,
    seed: int,
    *,
    crisis_boost: float = 1.0,
) -> tuple[SpotMarketPanel, VolatilityRadarPanel | None, tuple[str, ...]]:
    """Synthesize one realistic multi-asset alternate timeline preserving gaps & contagion.

    ``crisis_boost > 1.0`` optionally increases the probability of entering CRISIS_PANIC
    blocks for severe stress-testing (default ``1.0`` matches empirical 2019–2026 frequency).
    """
    if n_days < 30:
        raise ValueError("n_days must be at least 30")
    rng = np.random.default_rng(seed)
    t_hist, n_assets = model.panel.n_days, model.panel.n_assets
    p_end_block = 1.0 / max(2.0, float(model.mean_block_length))

    trans = model.transition_matrix.copy()
    if crisis_boost != 1.0:
        trans[:, 3] *= crisis_boost
        trans = trans / trans.sum(axis=1, keepdims=True)

    # Sample day indices in contiguous regime-conditioned blocks
    sampled_idx = np.empty(n_days, dtype=int)
    sampled_regimes: list[str] = []

    # Start in a calm/empirical initial regime
    cur_reg = int(rng.choice(4, p=trans.mean(axis=0)))
    cursor = int(rng.choice(model.regime_indices[REALITY_REGIMES[cur_reg]]))
    for t in range(n_days):
        if t == 0:
            sampled_idx[0] = cursor
            sampled_regimes.append(REALITY_REGIMES[cur_reg])
            continue
        # Decide whether to continue contiguous historical block or jump via Markov transition
        if rng.random() < p_end_block or cursor + 1 >= t_hist:
            cur_reg = int(rng.choice(4, p=trans[cur_reg]))
            cursor = int(rng.choice(model.regime_indices[REALITY_REGIMES[cur_reg]]))
        else:
            cursor += 1
        sampled_idx[t] = cursor
        sampled_regimes.append(model.regime_labels[cursor])

    # Reconstruct price series multiplicatively while preserving EXACT real overnight gaps & intraday moves
    close = np.empty((n_days, n_assets), dtype=float)
    op = np.empty((n_days, n_assets), dtype=float)
    hi = np.empty((n_days, n_assets), dtype=float)
    lo = np.empty((n_days, n_assets), dtype=float)
    vol = model.panel.volume[sampled_idx].copy()
    tbv = (
        vol * model.taker_buy_share[sampled_idx]
        if model.taker_buy_share is not None
        else None
    )

    close[0] = 100.0
    op[0] = 100.0
    hi[0] = 100.0 * model.high_over_open[sampled_idx[0]]
    lo[0] = 100.0 * model.low_over_open[sampled_idx[0]]

    for t in range(1, n_days):
        h_idx = sampled_idx[t]
        # Exact overnight gap from previous synthetic close -> synthetic open
        op[t] = close[t - 1] * (1.0 + model.overnight_returns[h_idx])
        # Exact intraday move from synthetic open -> synthetic close
        close[t] = op[t] * (1.0 + model.intraday_returns[h_idx])
        hi[t] = np.maximum(np.maximum(op[t], close[t]), op[t] * model.high_over_open[h_idx])
        lo[t] = np.minimum(np.minimum(op[t], close[t]), op[t] * model.low_over_open[h_idx])

    # Reuse calendar dates from real history if same length, else generate synthetic YYYY-MM-DD
    if n_days <= len(model.panel.dates):
        dates = model.panel.dates[-n_days:]
    else:
        dates = tuple(f"{2020 + i // 252:04d}-{(i % 252) // 21 + 1:02d}-{(i % 21) + 1:02d}" for i in range(n_days))

    alt_panel = SpotMarketPanel(
        name=f"{model.name}_alt_seed{seed}",
        symbols=model.panel.symbols,
        dates=dates,
        close=close,
        raw_close=close.copy(),
        open=op,
        high=hi,
        low=lo,
        volume=vol,
        taker_buy_volume=tbv,
    )

    alt_radar = None
    if model.radar is not None:
        alt_radar = VolatilityRadarPanel(
            dates=dates,
            vix=model.radar.vix[sampled_idx].copy(),
            vix3m=model.radar.vix3m[sampled_idx].copy(),
        )
    return alt_panel, alt_radar, tuple(sampled_regimes)


def compute_reality_diagnostics(
    panel: SpotMarketPanel,
    anchor_symbol: str,
    risk_symbols: tuple[str, ...],
    trading_days_per_year: int = 252,
) -> dict:
    """Measure key crisis, fat-tail, overnight-gap, and contagion fidelity metrics."""
    a_idx = panel.idx(anchor_symbol)
    rets = panel.returns()
    a_ret = rets[1:, a_idx]
    a_close = panel.close[:, a_idx]
    on_ret, _ = decompose_overnight_intraday(panel)
    a_on = on_ret[1:, a_idx]

    mu = float(np.mean(a_ret))
    sd = float(np.std(a_ret, ddof=1))
    z = (a_ret - mu) / max(1e-12, sd)
    skew = float(np.mean(z ** 3))
    excess_kurt = float(np.mean(z ** 4) - 3.0)

    # Multi-day crash tails
    ret5 = a_close[5:] / a_close[:-5] - 1.0
    ret21 = a_close[21:] / a_close[:-21] - 1.0
    peaks = np.maximum.accumulate(a_close)
    max_dd = float(np.min(a_close / peaks - 1.0))

    # Volatility clustering: lag-1 autocorrelation of |return|
    abs_r = np.abs(a_ret)
    vol_clust = float(np.corrcoef(abs_r[:-1], abs_r[1:])[0, 1]) if len(abs_r) > 5 else 0.0

    # Cross-asset contagion: avg pairwise correlation on calm days vs worst 5% stress days
    r_idx = [panel.idx(s) for s in risk_symbols]
    sub = rets[1:, r_idx]
    stress_cut = float(np.quantile(a_ret, 0.05))
    calm_mask = a_ret > stress_cut
    stress_mask = a_ret <= stress_cut

    def _avg_offdiag_corr(mat: np.ndarray) -> float:
        if mat.shape[0] < 5 or mat.shape[1] < 2:
            return 0.0
        c = np.corrcoef(mat, rowvar=False)
        mask = ~np.eye(c.shape[0], dtype=bool)
        vals = c[mask]
        vals = vals[np.isfinite(vals)]
        return float(np.mean(vals)) if len(vals) else 0.0

    return {
        "days": panel.n_days,
        "ann_vol": float(sd * sqrt(trading_days_per_year)),
        "skewness": skew,
        "excess_kurtosis": excess_kurt,
        "worst_1d_drop": float(np.min(a_ret)),
        "worst_5d_crash": float(np.min(ret5)) if len(ret5) else 0.0,
        "worst_21d_crash": float(np.min(ret21)) if len(ret21) else 0.0,
        "max_drawdown": max_dd,
        "worst_overnight_gap": float(np.min(a_on)),
        "p01_overnight_gap": float(np.quantile(a_on, 0.01)),
        "vol_clustering_ac1": vol_clust,
        "calm_cross_asset_corr": _avg_offdiag_corr(sub[calm_mask]),
        "crash_cross_asset_corr": _avg_offdiag_corr(sub[stress_mask]),
    }


def run_realistic_spot_backtest(
    name: str,
    panel: SpotMarketPanel,
    target_weights: np.ndarray,
    *,
    friction: FrictionConfig = FrictionConfig(),
    cash_col_index: int | None = None,
    trading_days_per_year: int = 252,
    eval_start_index: int = 252,
) -> BacktestResult:
    """Long-only spot backtester with overnight gap risk (next_open) & volatility-linked panic slippage.

    In ``execution_mode="next_open"``:
      - Weights decided from data through close of day ``t`` execute at **day ``t+1``'s open**.
      - Therefore, the existing drifted portfolio endures day ``t+1``'s **overnight gap**
        before rebalancing, and the new weights earn day ``t+1``'s **intraday open->close** return!
      - Panic slippage widens dynamically whenever 5-day volatility exceeds 60-day baseline vol.
    """
    rets = panel.returns()
    on_ret, id_ret = decompose_overnight_intraday(panel)
    t_len, n_assets = rets.shape

    if target_weights.shape[0] != t_len:
        raise ValueError("target_weights row count must match panel days")
    if target_weights.shape[1] == n_assets:
        full_on, full_id, full_tot = on_ret, id_ret, rets
        extra_cash = False
    elif target_weights.shape[1] == n_assets + 1:
        z = np.zeros((t_len, 1), dtype=float)
        full_on = np.hstack([on_ret, z])
        full_id = np.hstack([id_ret, z])
        full_tot = np.hstack([rets, z])
        extra_cash = True
    else:
        raise ValueError("target_weights columns must be N or N+1")

    if np.any(~np.isfinite(target_weights)):
        raise ValueError(f"{name}: non-finite weights")
    if np.any(target_weights < -1e-9):
        raise ValueError(f"{name}: negative weight forbidden (spot-only)")
    if np.any(np.abs(target_weights.sum(axis=1) - 1.0) > 1e-5):
        raise ValueError(f"{name}: weights must sum to 1.0")

    # Precompute causal trailing volatility shock ratio per asset (vectorized for speed)
    n_cols = full_tot.shape[1]
    slip_bps_mat = np.full((t_len, n_cols), friction.base_fee_bps + friction.base_spread_bps, dtype=float)
    if t_len > 60:
        from numpy.lib.stride_tricks import sliding_window_view
        w5 = sliding_window_view(rets, 5, axis=0)      # (t_len - 4, n_assets, 5)
        w60 = sliding_window_view(rets, 60, axis=0)    # (t_len - 59, n_assets, 60)
        vol5 = np.std(w5[56:], axis=2)                 # aligns to t = 60 .. t_len - 1
        vol60 = np.std(w60[1:], axis=2)                # aligns to t = 60 .. t_len - 1
        ratio = vol5 / np.maximum(1e-6, vol60)
        panic_mult = 1.0 + friction.panic_slippage_mult * (np.maximum(0.0, ratio - 1.0) ** 1.5)
        panic_mult = np.minimum(friction.max_panic_multiplier, panic_mult)
        slip_bps_mat[60:, :n_assets] = friction.base_fee_bps + friction.base_spread_bps * panic_mult
    if extra_cash:
        slip_bps_mat[:, -1] = 0.0  # Moving into/out of spot cash has no extra cash-leg spread

    cash_idx = (n_cols - 1) if extra_cash else cash_col_index
    current_w = np.zeros(n_cols, dtype=float)
    if cash_idx is not None:
        current_w[cash_idx] = 1.0
    else:
        current_w = target_weights[0].copy()

    net_rets = np.zeros(t_len, dtype=float)
    turnover = np.zeros(t_len, dtype=float)
    cash_w = np.zeros(t_len, dtype=float)
    paid_bps_list: list[float] = []

    for t in range(t_len - 1):
        desired = target_weights[t]
        if friction.execution_mode == "next_open":
            # 1. Existing holdings endure day t+1's overnight gap BEFORE rebalancing at open!
            gap_gross = float(np.dot(current_w, full_on[t + 1]))
            after_gap_val = current_w * (1.0 + full_on[t + 1])
            denom_gap = float(np.sum(after_gap_val))
            w_at_open = after_gap_val / denom_gap if denom_gap > 1e-12 else current_w.copy()

            # 2. Rebalance at day t+1 open with panic slippage (using causal vol ratio through day t)
            diffs = np.abs(desired - w_at_open)
            l1_diff = float(np.sum(diffs))
            tc = float(np.dot(diffs, slip_bps_mat[t] / 10_000.0))
            if l1_diff > 1e-6:
                paid_bps_list.append((tc / l1_diff) * 10_000.0)

            # 3. New target weights earn day t+1 intraday return (open -> close)
            intra_gross = float(np.dot(desired, full_id[t + 1]))
            net_rets[t + 1] = (1.0 + gap_gross) * (1.0 - tc) * (1.0 + intra_gross) - 1.0

            grown = desired * (1.0 + full_id[t + 1])
            denom = float(np.sum(grown))
            current_w = grown / denom if denom > 1e-12 else desired.copy()
        else:
            diffs = np.abs(desired - current_w)
            l1_diff = float(np.sum(diffs))
            tc = float(np.dot(diffs, slip_bps_mat[t] / 10_000.0))
            if l1_diff > 1e-6:
                paid_bps_list.append((tc / l1_diff) * 10_000.0)
            gross = float(np.dot(desired, full_tot[t + 1]))
            net_rets[t + 1] = gross - tc

            grown = desired * (1.0 + full_tot[t + 1])
            denom = float(np.sum(grown))
            current_w = grown / denom if denom > 1e-12 else desired.copy()

        turnover[t + 1] = l1_diff
        if cash_idx is not None:
            cash_w[t + 1] = float(desired[cash_idx])

    start_date = panel.dates[min(eval_start_index, t_len - 2)]
    full_m = compute_metrics(
        panel.dates, net_rets, turnover, cash_w,
        trading_days_per_year=trading_days_per_year,
        start_date=start_date,
    )
    full_m["avg_effective_cost_bps"] = float(np.mean(paid_bps_list)) if paid_bps_list else 0.0
    full_m["max_effective_cost_bps"] = float(np.max(paid_bps_list)) if paid_bps_list else 0.0
    equity = np.cumprod(1.0 + net_rets)
    return BacktestResult(
        name=name,
        dates=panel.dates,
        equity=equity,
        daily_returns=net_rets,
        weights=target_weights,
        turnover=turnover,
        cash_weight=cash_w,
        metrics={"full": full_m},
    )
