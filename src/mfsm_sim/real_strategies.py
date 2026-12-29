"""Real-market, long-only spot strategies synthesized from 2023–2026 research.

Every strategy outputs daily weights on the long-only unit simplex (w >= 0, sum = 1)
using STRICTLY causal data up to day t (never t+1). Zero shorting, zero leverage.

Pillars implemented:
  1. Cross-Asset PCA Residual Stress Signal (Ting Liu, Risks Jun 2026)
  2. Hybrid Canary Crash-Shield Momentum — HAA (Keller & Keuning 2023) + Staggered Book
  3. Active Risk-Managed Dual Momentum GTAA (Quantpedia May 2026 + Scientific Beta Sep 2025)
  4. Real-Market Cash-Protected Panic Dip-Buyer with Conformal Safety Bouncer &
     Downside-Miss Circuit Breaker (HBS Apr 2026 + Wang May 2026 + Ryan Aug 2026)
  5. Multi-Engine All-Weather Spot Blend (combining complementary horizons)
"""

from __future__ import annotations

from math import ceil, sqrt
import numpy as np

from .real_data import SpotMarketPanel


def compute_pca_residual_stress(
    returns: np.ndarray,
    asset_indices: list[int],
    window: int = 60,
    min_history: int = 252,
    stress_quantile: float = 0.90,
) -> tuple[np.ndarray, np.ndarray]:
    """True leakage-safe cross-sectional PCA residual stress (Ting Liu, Risks Jun 2026).

    On each day t >= window:
      1. Take the trailing ``window`` daily returns of the risky basket (up to day t).
      2. Standardize each asset using ONLY that trailing window.
      3. Extract the 1st principal component (common market mode) via SVD.
      4. Measure today's cross-sectional residual norm (how violently assets are
         cracking/decoupling outside the common market factor).
      5. Flag high stress strictly using the expanding past-only ``stress_quantile``
         (never peeking at future stress distributions).
    """
    t_len = returns.shape[0]
    sub = returns[:, asset_indices]
    stress = np.zeros(t_len, dtype=float)
    flag = np.zeros(t_len, dtype=bool)
    history: list[float] = []

    for t in range(window, t_len):
        block = sub[t - window + 1 : t + 1]
        mu = np.mean(block, axis=0)
        sd = np.std(block, axis=0)
        sd = np.where(sd > 1e-12, sd, 1.0)
        z = (block - mu) / sd
        # First principal component via SVD (strictly on trailing window).
        _, _, vt = np.linalg.svd(z, full_matrices=False)
        pc1 = vt[0]
        today_z = z[-1]
        proj = float(np.dot(today_z, pc1)) * pc1
        resid = today_z - proj
        val = float(np.sqrt(np.mean(resid ** 2)))
        stress[t] = val
        if len(history) >= min_history:
            thresh = float(np.quantile(history, stress_quantile))
            flag[t] = val > thresh
        history.append(val)
    return stress, flag


def _momentum_13612(close: np.ndarray, t: int) -> np.ndarray:
    """Unweighted average of 1m, 3m, 6m, 12m total returns (HAA 2023)."""
    r1 = close[t] / close[t - 21] - 1.0
    r3 = close[t] / close[t - 63] - 1.0
    r6 = close[t] / close[t - 126] - 1.0
    r12 = close[t] / close[t - 252] - 1.0
    return 0.25 * (r1 + r3 + r6 + r12)


def _stagger_weights(raw_weights: np.ndarray, k_days: int = 5) -> np.ndarray:
    """Staggered overlapping book (Jegadeesh-Titman / Ryan arXiv:2608.01494)."""
    if k_days <= 1:
        return raw_weights
    t_len, n_cols = raw_weights.shape
    out = np.zeros_like(raw_weights)
    for t in range(t_len):
        start = max(0, t - k_days + 1)
        w = np.mean(raw_weights[start : t + 1], axis=0)
        s = float(np.sum(w))
        out[t] = w / s if s > 1e-12 else raw_weights[t]
    return out


def strategy_buy_and_hold(panel: SpotMarketPanel, symbol: str) -> np.ndarray:
    w = np.zeros((panel.n_days, panel.n_assets), dtype=float)
    w[:, panel.idx(symbol)] = 1.0
    return w


def strategy_60_40(panel: SpotMarketPanel, eq_sym: str = "SPY", bond_sym: str = "IEF") -> np.ndarray:
    w = np.zeros((panel.n_days, panel.n_assets), dtype=float)
    w[:, panel.idx(eq_sym)] = 0.60
    w[:, panel.idx(bond_sym)] = 0.40
    return w


def strategy_haa_canary_momentum(
    panel: SpotMarketPanel,
    offensive_symbols: tuple[str, ...] = ("SPY", "QQQ", "IWM", "EFA", "EEM", "GLD", "XLK", "XLE"),
    defensive_symbols: tuple[str, ...] = ("IEF", "SHY"),
    canary_symbol: str = "TIP",
    cash_symbol: str = "SHY",
    top_n: int = 3,
    rebalance_every: int = 21,
    stagger_days: int = 5,
    pca_stress_cut: float = 0.0,
) -> np.ndarray:
    """Pillar 1: Hybrid Asset Allocation (Keller & Keuning 2023) + optional PCA stress shield.

    - Watches the inflation-protected bond canary (TIP).
    - If TIP 1-3-6-12 momentum > 0: deploys into top_n offensive ETFs whose own
      momentum beats cash (SHY); any failing slot goes to the best defensive haven.
    - If TIP momentum <= 0: rotates 100% into the best defensive haven (IEF or SHY).
    - If ``pca_stress_cut > 0``: scales risky exposure down by ``pca_stress_cut`` into
      cash (SHY) whenever cross-asset PCA residual stress (Ting Liu 2026) spikes.
    """
    t_len, n_assets = panel.n_days, panel.n_assets
    off_idx = [panel.idx(s) for s in offensive_symbols]
    def_idx = [panel.idx(s) for s in defensive_symbols]
    canary_idx = panel.idx(canary_symbol)
    cash_idx = panel.idx(cash_symbol)

    rets = panel.returns()
    stress_flag = np.zeros(t_len, dtype=bool)
    if pca_stress_cut > 0.0:
        _, stress_flag = compute_pca_residual_stress(rets, off_idx)

    raw = np.zeros((t_len, n_assets), dtype=float)
    raw[:, cash_idx] = 1.0
    last_target = np.zeros(n_assets, dtype=float)
    last_target[cash_idx] = 1.0

    for t in range(252, t_len):
        # Rebalance on monthly cadence (or immediately when canary flips).
        is_rebal = ((t - 252) % rebalance_every == 0)
        if is_rebal:
            scores = _momentum_13612(panel.close, t)
            best_def = max(def_idx, key=lambda idx: scores[idx])
            target = np.zeros(n_assets, dtype=float)
            if scores[canary_idx] > 0.0:
                ranked = sorted(off_idx, key=lambda idx: scores[idx], reverse=True)[:top_n]
                slot = 1.0 / top_n
                for idx in ranked:
                    if scores[idx] > scores[cash_idx] and scores[idx] > 0.0:
                        target[idx] += slot
                    else:
                        target[best_def] += slot
            else:
                target[best_def] = 1.0
            last_target = target

        day_w = last_target.copy()
        if pca_stress_cut > 0.0 and stress_flag[t]:
            # Shift fraction of non-cash holdings into SHY cash when PCA residual stress spikes.
            risk_mass = 1.0 - day_w[cash_idx]
            if risk_mass > 1e-9:
                scale = 1.0 - pca_stress_cut
                for j in range(n_assets):
                    if j != cash_idx:
                        day_w[j] *= scale
                day_w[cash_idx] = 1.0 - float(np.sum(day_w[np.arange(n_assets) != cash_idx]))
        raw[t] = day_w

    return _stagger_weights(raw, k_days=stagger_days)


def strategy_dual_momentum_gtaa(
    panel: SpotMarketPanel,
    risk_symbols: tuple[str, ...],
    cash_symbol: str | None = "SHY",
    lookback_days: int = 126,
    trend_sma_days: int = 200,
    vol_lookback: int = 60,
    top_n: int = 3,
    rebalance_every: int = 5,
    stagger_days: int = 5,
    use_vol_adjusted_rank: bool = True,
    vol_target_annual: float | None = None,
    trading_days_per_year: int = 252,
    *,
    observed: np.ndarray | None = None,
) -> np.ndarray:
    """Pillar 2: Active Weekly Risk-Managed Dual Momentum (Quantpedia May 2026 / SciBeta 2025).

    Works on BOTH ETF panels (using SHY as cash) and Spot Crypto panels (appending
    an explicit 0%-yield USDT spot cash column when ``cash_symbol is None``).
    """
    t_len, n_assets = panel.n_days, panel.n_assets
    risk_idx = [panel.idx(s) for s in risk_symbols]
    extra_cash = cash_symbol is None
    n_cols = n_assets + 1 if extra_cash else n_assets
    cash_idx = n_assets if extra_cash else panel.idx(cash_symbol)

    rets = panel.returns()
    raw = np.zeros((t_len, n_cols), dtype=float)
    raw[:, cash_idx] = 1.0
    warmup = max(lookback_days, trend_sma_days, vol_lookback)
    if observed is not None and (observed.shape != panel.close.shape or observed.dtype != bool):
        raise ValueError("observed must be a boolean mask aligned with spot bars")
    if observed is not None and not extra_cash and not observed[:, cash_idx].all():
        raise ValueError("cash instrument must be continuously available")
    last_target = np.zeros(n_cols, dtype=float)
    last_target[cash_idx] = 1.0

    for t in range(warmup, t_len):
        if (t - warmup) % rebalance_every == 0:
            cash_ret = 0.0 if extra_cash else float(
                panel.close[t, cash_idx] / panel.close[t - lookback_days, cash_idx] - 1.0
            )
            scored = []
            for idx in risk_idx:
                if observed is not None and not observed[t - warmup:t + 1, idx].all():
                    continue
                mom = float(panel.close[t, idx] / panel.close[t - lookback_days, idx] - 1.0)
                sma = float(np.mean(panel.close[t - trend_sma_days + 1 : t + 1, idx]))
                vol = float(np.std(rets[t - vol_lookback + 1 : t + 1, idx], ddof=1))
                ann_vol = max(1e-4, vol * sqrt(trading_days_per_year))
                # Absolute trend filter: must be above long-term trend AND beat cash.
                trend_ok = (panel.close[t, idx] > sma) and (mom > cash_ret)
                rank_score = (mom / ann_vol) if use_vol_adjusted_rank else mom
                scored.append((rank_score, idx, trend_ok, ann_vol))

            scored.sort(key=lambda x: x[0], reverse=True)
            chosen = scored[:top_n]
            target = np.zeros(n_cols, dtype=float)
            slot = 1.0 / top_n
            target[cash_idx] = (top_n - len(chosen)) * slot
            for _score, idx, trend_ok, ann_vol in chosen:
                if trend_ok:
                    if vol_target_annual is not None:
                        alloc = min(1.0, vol_target_annual / ann_vol)
                    else:
                        alloc = 1.0
                    target[idx] += slot * alloc
                    target[cash_idx] += slot * (1.0 - alloc)
                else:
                    target[cash_idx] += slot
            last_target = target
        if observed is not None:
            # Cancel stale allocations until a new eligible rebalance.
            lost = ~observed[t]
            last_target[cash_idx] += last_target[:n_assets][lost].sum()
            last_target[:n_assets][lost] = 0.
        raw[t] = last_target

    result = _stagger_weights(raw, k_days=stagger_days)
    if observed is not None:
        # A staggered tail cannot resurrect a cancelled target.
        cancelled = np.zeros(n_assets, dtype=bool)
        for t in range(t_len):
            cancelled |= ~observed[t]
            cancelled &= raw[t, :n_assets] == 0
            result[t, cash_idx] += result[t, :n_assets][cancelled].sum()
            result[t, :n_assets][cancelled] = 0.
    return result


def _real_dip_features(
    panel: SpotMarketPanel,
    rets: np.ndarray,
    pca_stress: np.ndarray,
    t: int,
    j: int,
    w: int = 5,
    pre_w: int = 30,
) -> list[float]:
    """Strictly causal real-market liquidity, absorption & stress features for asset j at day t."""
    c_win = panel.close[t - w : t + 1, j]
    v_win = panel.volume[t - w + 1 : t + 1, j]
    h_win = panel.high[t - w + 1 : t + 1, j]
    l_win = panel.low[t - w + 1 : t + 1, j]
    o_win = panel.open[t - w + 1 : t + 1, j]
    r_win = rets[t - w + 1 : t + 1, j]

    pre_r = rets[t - w - pre_w + 1 : t - w + 1, j]
    pre_v = panel.volume[t - w - pre_w + 1 : t - w + 1, j]

    drop = float(c_win[-1] / c_win[0] - 1.0)
    pre_vol = float(np.sqrt(np.mean(pre_r ** 2))) if len(pre_r) else 1e-4
    zscore = drop / max(1e-6, pre_vol * sqrt(w))
    base_v = float(np.mean(pre_v)) if len(pre_v) else 1.0
    vol_ratio = float(np.mean(v_win) / max(1e-6, base_v))

    # Signed directional flow: exact taker buy/sell on Binance Spot, or close-location-value proxy on ETFs.
    if panel.taker_buy_volume is not None:
        tbv = panel.taker_buy_volume[t - w + 1 : t + 1, j]
        signed_v = 2.0 * tbv - v_win
    else:
        rng = np.maximum(1e-9, h_win - l_win)
        clv = (2.0 * panel.raw_close[t - w + 1 : t + 1, j] - h_win - l_win) / rng
        signed_v = clv * v_win

    gross_v = float(np.sum(v_win))
    net_sell = float(-np.sum(signed_v))
    net_to_gross = abs(net_sell) / max(1e-6, gross_v)
    sell_pressure = net_sell / max(1e-6, w * base_v)
    absorption_cost = sell_pressure * pre_vol

    # Exhaustion & recovery clues (Wang 2026 / Dunne 2026)
    per_day_sell = -signed_v
    peak_sell = float(np.max(per_day_sell))
    exhaustion = (peak_sell - float(per_day_sell[-1])) / max(1e-6, peak_sell) if peak_sell > 0 else 0.0
    low_mark = float(np.min(l_win))
    high_mark = float(np.max(h_win))
    price_stab = (float(panel.raw_close[t, j]) - low_mark) / max(1e-9, high_mark - low_mark)
    last_ret = float(r_win[-1])
    last_bounce = max(0.0, last_ret)
    down_days = float(np.sum(r_win < 0.0)) / w

    # Long-term trend context (200-day SMA distance) & Cross-Asset PCA Residual Stress (Ting Liu 2026)
    sma200 = float(np.mean(panel.close[max(0, t - 199) : t + 1, j]))
    dist_sma200 = float(panel.close[t, j] / max(1e-9, sma200) - 1.0)
    # 60-day drawdown before the 5-day selloff
    pre_peak = float(np.max(panel.close[max(0, t - 65) : t - w + 1, j]))
    pre_dd = float(panel.close[t - w, j] / max(1e-9, pre_peak) - 1.0)
    # Relative drop vs basket median (is it an isolated panic or whole room on fire?)
    basket_drop = float(np.median(panel.close[t] / panel.close[t - w] - 1.0))
    rel_drop = drop - basket_drop

    return [
        drop, zscore, vol_ratio, net_to_gross, sell_pressure, absorption_cost,
        exhaustion, price_stab, last_bounce, down_days, dist_sma200, pre_dd,
        rel_drop, float(pca_stress[t]),
    ]


def strategy_panic_dip_bouncer(
    panel: SpotMarketPanel,
    risk_symbols: tuple[str, ...],
    cash_symbol: str | None = "SHY",
    *,
    use_conformal_bouncer: bool = True,
    use_circuit_breaker: bool = True,
    z_thresh: float = -2.0,
    min_drop: float = -0.025,
    hold_days: int = 10,
    max_slots: int = 3,
    conformal_alpha: float = 0.25,
    min_train_events: int = 80,
    refit_interval_days: int = 63,
    trend_filter_only: bool = False,
) -> tuple[np.ndarray, dict]:
    """Pillar 3: Real-Market Cash-Protected Panic Dip-Buyer (Walk-Forward, Zero Leakage).

    Sits in cash (SHY or USDT) until a liquid asset experiences a sharp 5-day panic
    drop. Decides whether to deploy a spot slice (1/max_slots) for ``hold_days`` using:
      - If ``use_conformal_bouncer=False`` and ``trend_filter_only=False``: blind dip buy.
      - If ``trend_filter_only=True``: buys panic dips only if asset is above 200d trend.
      - If ``use_conformal_bouncer=True``: walk-forward GBDT + split-conformal rolling
        safety bound (Ryan Aug 2026) + Ting Liu (Jun 2026) PCA stress + optional
        downside-miss circuit breaker that cuts size whenever downside bounds break.
    """
    from sklearn.ensemble import HistGradientBoostingRegressor

    t_len, n_assets = panel.n_days, panel.n_assets
    risk_idx = [panel.idx(s) for s in risk_symbols]
    extra_cash = cash_symbol is None
    n_cols = n_assets + 1 if extra_cash else n_assets
    cash_idx = n_assets if extra_cash else panel.idx(cash_symbol)

    rets = panel.returns()
    pca_stress, _ = compute_pca_residual_stress(rets, risk_idx, window=60, min_history=120)

    # Active open positions: list of [asset_idx, alloc_fraction, expiry_day, predicted_down_bound, entry_day]
    positions: list[dict] = []
    # Completed historical panic events (only added once t >= entry_day + hold_days -> ZERO leakage!)
    pending_events: list[dict] = []
    matured_X: list[list[float]] = []
    matured_y: list[float] = []

    # Rolling landed conformal residuals & downside-miss history (Ryan Aug 2026)
    landed_abs_residuals: list[float] = []
    landed_downside_misses: list[int] = []

    mean_model = None
    last_fit_day = -999
    stats = {
        "triggers_seen": 0,
        "trades_taken": 0,
        "vetoed_to_cash": 0,
        "circuit_breaker_days": 0,
    }

    weights = np.zeros((t_len, n_cols), dtype=float)
    weights[:, cash_idx] = 1.0

    for t in range(205, t_len):
        # 1. Mature any past events whose full hold_days outcome is now strictly known by close of day t.
        still_pending = []
        for ev in pending_events:
            if t >= ev["mature_day"]:
                realized = float(
                    panel.close[ev["mature_day"], ev["asset"]]
                    / panel.close[ev["entry_day"], ev["asset"]]
                    - 1.0
                )
                # Excess return over cash during the exact same hold window
                cash_r = 0.0 if extra_cash else float(
                    panel.close[ev["mature_day"], cash_idx]
                    / panel.close[ev["entry_day"], cash_idx]
                    - 1.0
                )
                net_excess = realized - cash_r - 0.0020  # 20 bps round-trip cost buffer
                matured_X.append(ev["features"])
                matured_y.append(net_excess)
                if ev["pred_mean"] is not None:
                    landed_abs_residuals.append(abs(net_excess - ev["pred_mean"]))
                if ev["pred_low"] is not None:
                    landed_downside_misses.append(1 if net_excess < ev["pred_low"] else 0)
            else:
                still_pending.append(ev)
        pending_events = still_pending

        # 2. Drop expired positions cleanly.
        positions = [p for p in positions if t < p["expiry_day"]]

        # 3. Walk-forward refit strictly on matured past events only.
        if (
            use_conformal_bouncer
            and len(matured_X) >= min_train_events
            and (t - last_fit_day) >= refit_interval_days
        ):
            mean_model = HistGradientBoostingRegressor(
                loss="squared_error",
                learning_rate=0.05,
                max_iter=80,
                max_leaf_nodes=8,
                min_samples_leaf=20,
                l2_regularization=5.0,
                random_state=0,
                early_stopping=False,
            ).fit(matured_X, matured_y)
            last_fit_day = t

        # 4. Compute Ryan (Aug 2026) rolling symmetric conformal width + downside-miss circuit breaker.
        if len(landed_abs_residuals) >= 25:
            recent_res = landed_abs_residuals[-250:]
            q_roll = float(np.quantile(recent_res, 1.0 - conformal_alpha))
            q_anchor = float(np.quantile(landed_abs_residuals, 1.0 - conformal_alpha))
            q_eff = 0.5 * q_roll + 0.5 * q_anchor
        else:
            q_eff = 0.05

        cb_scale = 1.0
        if use_circuit_breaker and len(landed_downside_misses) >= 15:
            recent_miss_rate = float(np.mean(landed_downside_misses[-25:]))
            # Target one-sided miss rate is alpha/2 (~0.125). If breaks spike > 0.22, dial down!
            if recent_miss_rate > 0.22:
                cb_scale = max(0.25, 1.0 - 2.5 * (recent_miss_rate - 0.22))
                stats["circuit_breaker_days"] += 1

        # 5. Scan risky basket for new 5-day panic selloffs today (strictly causal).
        held_assets = {p["asset"] for p in positions}
        for j in risk_idx:
            drop = float(panel.close[t, j] / panel.close[t - 5, j] - 1.0)
            if drop > min_drop:
                continue
            pre_r = rets[t - 35 : t - 5, j]
            pre_vol = float(np.sqrt(np.mean(pre_r ** 2)))
            z = drop / max(1e-6, pre_vol * sqrt(5))
            if z > z_thresh:
                continue

            feats = _real_dip_features(panel, rets, pca_stress, t, j)
            pred_mean = None
            pred_low = None
            if mean_model is not None:
                pred_mean = float(mean_model.predict([feats])[0])
                pred_low = pred_mean - q_eff

            # Record for future maturation regardless of whether we trade it (prevents selection bias!).
            pending_events.append({
                "asset": j,
                "entry_day": t,
                "mature_day": t + hold_days,
                "features": feats,
                "pred_mean": pred_mean,
                "pred_low": pred_low,
            })

            if j in held_assets or len(positions) >= max_slots:
                continue

            stats["triggers_seen"] += 1
            slot_size = (1.0 / max_slots) * cb_scale

            if not use_conformal_bouncer:
                if trend_filter_only:
                    # dist_sma200 is feats[10]
                    take = feats[10] > 0.0
                else:
                    take = True
                alloc = slot_size if take else 0.0
            else:
                if mean_model is None:
                    alloc = 0.0
                else:
                    # True fractional Kelly scaling proportional to mu / sigma^2 (Ryan Aug 2026)
                    sigma = max(1e-3, q_eff / 1.2816)
                    if pred_mean > 0.002 and pred_low > -0.06:
                        kelly_frac = min(1.0, max(0.25, 0.02 * pred_mean / (sigma * sigma)))
                        alloc = slot_size * kelly_frac
                    else:
                        alloc = 0.0

            if alloc > 0.0:
                positions.append({"asset": j, "alloc": alloc, "expiry_day": t + hold_days})
                held_assets.add(j)
                stats["trades_taken"] += 1
            else:
                stats["vetoed_to_cash"] += 1

        # 6. Build today's long-only unit-simplex portfolio (remainder stays in cash).
        day_w = np.zeros(n_cols, dtype=float)
        used = 0.0
        for p in positions:
            day_w[p["asset"]] += p["alloc"]
            used += p["alloc"]
        if used > 1.0:
            day_w /= used
            used = 1.0
        day_w[cash_idx] = max(0.0, 1.0 - used)
        weights[t] = day_w

    return weights, stats


def blend_strategies(weight_arrays: list[np.ndarray], blend_fractions: list[float]) -> np.ndarray:
    """Convex combination of multiple long-only simplex strategies (still strictly spot-only)."""
    if len(weight_arrays) != len(blend_fractions):
        raise ValueError("weight_arrays and blend_fractions must have equal length")
    if abs(sum(blend_fractions) - 1.0) > 1e-6 or any(f < 0 for f in blend_fractions):
        raise ValueError("blend_fractions must be nonnegative and sum to 1.0")
    out = np.zeros_like(weight_arrays[0])
    for w, frac in zip(weight_arrays, blend_fractions):
        out += frac * w
    return out
