"""Structural-plumbing alpha engines tested strictly on real 100% spot-only markets.

Implements four unconventional, non-chart-pattern market-structure edges:
  1. Two-Tribes Clock Decomposition (Lou, Polk & Skouras; Overnight vs. Daytime on
     ETFs + Asia/Europe/US session anatomy & accumulation divergence on Spot Crypto)
  2. Invisible Physics Switch (Read-Only VIX/VIX3M Term-Structure Radar on Spot ETFs
     + Read-Only Perpetual Funding Crowding/Capitulation Radar on Spot Crypto)
  3. Forced Mechanical Giants (Harvey, Mazzoleni & Melone, NBER w33554, 2025:
     60/40 Pension Month-End & Quarter-End Calendar Rebalancing)
  4. Upgraded Survivor #1 (True T-Bill BIL Canary Crash-Shield + VIX/Overnight upgrades)
"""

from __future__ import annotations

from math import sqrt
import numpy as np

from .real_data import SpotMarketPanel
from .real_strategies import _momentum_13612, _stagger_weights
from .structural_data import CryptoSessionPanel, VolatilityRadarPanel


def decompose_overnight_intraday(panel: SpotMarketPanel) -> tuple[np.ndarray, np.ndarray]:
    """Exact dividend/split-clean Lou-Polk-Skouras decomposition:
    (1 + r_total[t]) == (1 + r_overnight[t]) * (1 + r_intraday[t]).
    """
    total = panel.returns()
    for prices in (panel.open, panel.raw_close):
        if prices.shape != total.shape or not np.isfinite(prices).all() or np.any(prices <= 0):
            raise ValueError("open and raw close prices must be aligned, finite and positive")
    intraday_factor = panel.raw_close / panel.open
    intraday = intraday_factor - 1.0
    intraday[0] = 0.0
    overnight = (1.0 + total) / intraday_factor - 1.0
    overnight[0] = 0.0
    return overnight, intraday


def strategy_vix_term_shield(
    panel: SpotMarketPanel,
    radar: VolatilityRadarPanel,
    risk_symbol: str = "SPY",
    cash_symbol: str = "BIL",
    warn_ratio: float = 0.96,
    panic_ratio: float = 1.02,
    smooth_days: int = 3,
) -> np.ndarray:
    """Read-only options term-structure weather radar governing a pure spot holding.

    - VIX/VIX3M < warn_ratio ("Molasses / Contango"): 100% spot risk asset.
    - Between warn_ratio and panic_ratio: linear ramp down into T-Bills (BIL).
    - VIX/VIX3M >= panic_ratio ("Nitroglycerin / Backwardation"): 100% T-Bills.
    """
    t_len, n = panel.n_days, panel.n_assets
    r_idx = panel.idx(risk_symbol)
    c_idx = panel.idx(cash_symbol)
    ratio = radar.term_ratio

    w = np.zeros((t_len, n), dtype=float)
    w[:, c_idx] = 1.0
    for t in range(smooth_days, t_len):
        avg_r = float(np.mean(ratio[t - smooth_days + 1 : t + 1]))
        if avg_r <= warn_ratio:
            risk_alloc = 1.0
        elif avg_r >= panic_ratio:
            risk_alloc = 0.0
        else:
            risk_alloc = (panic_ratio - avg_r) / (panic_ratio - warn_ratio)
        w[t, r_idx] = risk_alloc
        w[t, c_idx] = 1.0 - risk_alloc
    return w


def strategy_haa_with_vix_and_overnight(
    panel: SpotMarketPanel,
    radar: VolatilityRadarPanel | None = None,
    offensive_symbols: tuple[str, ...] = ("SPY", "QQQ", "IWM", "EFA", "EEM", "GLD", "XLK", "XLE"),
    defensive_symbols: tuple[str, ...] = ("IEF", "BIL"),
    canary_symbol: str = "TIP",
    cash_symbol: str = "BIL",
    top_n: int = 3,
    rebalance_every: int = 21,
    stagger_days: int = 5,
    use_vix_radar: bool = False,
    vix_panic_cut: float = 0.50,
    use_overnight_rank: bool = False,
) -> np.ndarray:
    """Upgraded Survivor #1 using true T-Bills (BIL) + optional VIX radar or Overnight ranking."""
    t_len, n = panel.n_days, panel.n_assets
    off_idx = [panel.idx(s) for s in offensive_symbols]
    def_idx = [panel.idx(s) for s in defensive_symbols]
    canary_idx = panel.idx(canary_symbol)
    cash_idx = panel.idx(cash_symbol)

    overnight_curve = None
    if use_overnight_rank:
        on_ret, _ = decompose_overnight_intraday(panel)
        overnight_curve = np.cumprod(1.0 + on_ret, axis=0)

    ratio = radar.term_ratio if (use_vix_radar and radar is not None) else None

    raw = np.zeros((t_len, n), dtype=float)
    raw[:, cash_idx] = 1.0
    last_target = np.zeros(n, dtype=float)
    last_target[cash_idx] = 1.0

    for t in range(252, t_len):
        if (t - 252) % rebalance_every == 0:
            scores = _momentum_13612(panel.close, t)
            rank_scores = (
                _momentum_13612(overnight_curve, t) if overnight_curve is not None else scores
            )
            best_def = max(def_idx, key=lambda idx: scores[idx])
            target = np.zeros(n, dtype=float)
            if scores[canary_idx] > 0.0:
                ranked = sorted(off_idx, key=lambda idx: rank_scores[idx], reverse=True)[:top_n]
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
        if ratio is not None:
            r3 = float(np.mean(ratio[t - 2 : t + 1]))
            if r3 > 1.02:
                # Nitroglycerin backwardation: dial risky non-cash holdings down into T-Bills.
                scale = 1.0 - vix_panic_cut
                for j in range(n):
                    if j != cash_idx and j not in def_idx:
                        day_w[j] *= scale
                day_w[cash_idx] = max(0.0, 1.0 - float(np.sum(day_w[np.arange(n) != cash_idx])))
        raw[t] = day_w

    return _stagger_weights(raw, k_days=stagger_days)


def strategy_pension_calendar_rebalance(
    panel: SpotMarketPanel,
    stock_symbol: str = "SPY",
    bond_symbol: str = "TLT",
    cash_symbol: str = "BIL",
    window_days: int = 4,
    drift_threshold: float = 0.025,
    quarter_end_only: bool = False,
) -> tuple[np.ndarray, dict]:
    """Forced Mechanical Giants: Harvey, Mazzoleni & Melone (NBER w33554, 2025).

    Pure long-only spot calendar harvest (sits in T-Bills 80–90% of the year):
      - Strictly before the final ``window_days`` trading days of a month (or quarter),
        compute period-to-date stock minus bond return (exact 60/40 pension drift direction).
      - If stocks beat bonds by > ``drift_threshold``, pensions must sell stocks & buy
        bonds into the close -> hold long bonds (TLT) for the final days.
      - If stocks trailed bonds by > ``drift_threshold``, pensions must buy stocks into
        the close -> hold stocks (SPY) for the final days.
      - Otherwise sit safely in T-Bills (BIL).
    """
    t_len, n = panel.n_days, panel.n_assets
    s_idx = panel.idx(stock_symbol)
    b_idx = panel.idx(bond_symbol)
    c_idx = panel.idx(cash_symbol)

    # Identify exact trading days remaining in each calendar month (calendar dates are known in advance!).
    ym = [d[:7] for d in panel.dates]
    month_positions: dict[str, list[int]] = {}
    for i, key in enumerate(ym):
        month_positions.setdefault(key, []).append(i)

    w = np.zeros((t_len, n), dtype=float)
    w[:, c_idx] = 1.0
    stats = {"stock_buy_windows": 0, "bond_buy_windows": 0, "skipped_windows": 0}

    sorted_months = sorted(month_positions.keys())
    for m_pos, key in enumerate(sorted_months):
        days = month_positions[key]
        if len(days) < window_days + 5:
            continue
        month_num = int(key[5:7])
        if quarter_end_only and month_num not in (3, 6, 9, 12):
            continue

        # Signal evaluation day: strictly BEFORE the final ``window_days`` trading days.
        entry_decision_day = days[-window_days - 1]
        if quarter_end_only:
            # Start of quarter = first trading day 2 months earlier (or earliest available)
            q_start_month = sorted_months[max(0, m_pos - 2)]
            period_start_day = month_positions[q_start_month][0]
        else:
            period_start_day = days[0]

        if period_start_day == 0 or entry_decision_day <= period_start_day:
            continue

        stock_ret = float(panel.close[entry_decision_day, s_idx] / panel.close[period_start_day, s_idx] - 1.0)
        bond_ret = float(panel.close[entry_decision_day, b_idx] / panel.close[period_start_day, b_idx] - 1.0)
        spread = stock_ret - bond_ret

        # Target weights set on [entry_decision_day .. days[-2]] earn returns on [days[-window_days] .. days[-1]].
        hold_decision_days = days[-window_days - 1 : -1]
        if spread >= drift_threshold:
            stats["bond_buy_windows"] += 1
            for d_idx in hold_decision_days:
                w[d_idx, c_idx] = 0.0
                w[d_idx, b_idx] = 1.0
        elif spread <= -drift_threshold:
            stats["stock_buy_windows"] += 1
            for d_idx in hold_decision_days:
                w[d_idx, c_idx] = 0.0
                w[d_idx, s_idx] = 1.0
        else:
            stats["skipped_windows"] += 1

    return w, stats


def strategy_crypto_funding_radar_trend(
    panel: SpotMarketPanel,
    daily_funding: np.ndarray,
    *,
    lookback_days: int = 60,
    trend_sma_days: int = 100,
    vol_lookback: int = 30,
    top_n: int = 3,
    rebalance_every: int = 5,
    stagger_days: int = 3,
    vol_target_annual: float = 0.35,
    use_funding_radar: bool = True,
    euphoria_annual_funding: float = 0.45,
    negative_funding_boost: bool = True,
) -> tuple[np.ndarray, dict]:
    """Survivor #2 Crypto Spot Trend + Read-Only Perpetual Funding Weather Radar.

    100% spot-only (coins + USDT cash). Never trades futures or shorts.
    Uses public Binance perpetual funding rates strictly as a crowding thermometer:
      - Annualized 7-day funding > ``euphoria_annual_funding`` (e.g. +45%/yr):
        leveraged longs are dangerously crowded -> automatically peel 50% of that
        coin into spot cash (taking profits into euphoria BEFORE the flush!).
      - Negative 7-day funding while trend is recovering -> mild crowding washout bonus.
    """
    t_len, n_assets = panel.n_days, panel.n_assets
    n_cols = n_assets + 1
    cash_idx = n_assets
    rets = panel.returns()

    # 7-day rolling annualized funding rate per coin (daily_funding is sum of 3x 8h prints)
    ann_funding_7d = np.zeros_like(daily_funding)
    for t in range(7, t_len):
        ann_funding_7d[t] = np.mean(daily_funding[t - 6 : t + 1], axis=0) * 365.0

    # Market-wide BTC+ETH average funding for macro euphoria/capitulation check
    btc_idx = panel.idx("BTCUSDT")
    eth_idx = panel.idx("ETHUSDT")

    raw = np.zeros((t_len, n_cols), dtype=float)
    raw[:, cash_idx] = 1.0
    warmup = max(lookback_days, trend_sma_days, vol_lookback)
    last_target = np.zeros(n_cols, dtype=float)
    last_target[cash_idx] = 1.0
    stats = {"euphoria_trim_days": 0, "capitulation_reentry_days": 0}

    for t in range(warmup, t_len):
        if (t - warmup) % rebalance_every == 0:
            scored = []
            for idx in range(n_assets):
                mom = float(panel.close[t, idx] / panel.close[t - lookback_days, idx] - 1.0)
                sma = float(np.mean(panel.close[t - trend_sma_days + 1 : t + 1, idx]))
                vol = float(np.std(rets[t - vol_lookback + 1 : t + 1, idx], ddof=1))
                ann_vol = max(1e-4, vol * sqrt(365.0))
                trend_ok = (panel.close[t, idx] > sma) and (mom > 0.0)
                # Capitulation washout check: if funding is deeply negative and coin just bounced off low
                if (
                    use_funding_radar
                    and negative_funding_boost
                    and not trend_ok
                    and ann_funding_7d[t, idx] < -0.10
                    and (panel.close[t, idx] / panel.close[t - 7, idx] - 1.0) > 0.04
                ):
                    trend_ok = True
                    stats["capitulation_reentry_days"] += 1
                rank_score = mom / ann_vol
                scored.append((rank_score, idx, trend_ok, ann_vol))

            scored.sort(key=lambda x: x[0], reverse=True)
            chosen = scored[:top_n]
            target = np.zeros(n_cols, dtype=float)
            slot = 1.0 / top_n
            for _sc, idx, trend_ok, ann_vol in chosen:
                if trend_ok:
                    alloc = min(1.0, vol_target_annual / ann_vol)
                    if use_funding_radar and ann_funding_7d[t, idx] > euphoria_annual_funding:
                        # Peel off half into spot cash during vertical leveraged euphoria!
                        alloc *= 0.50
                        stats["euphoria_trim_days"] += 1
                    target[idx] += slot * alloc
                    target[cash_idx] += slot * (1.0 - alloc)
                else:
                    target[cash_idx] += slot

            # Macro overheat guard: if BTC & ETH combined funding is extreme (> 60%/yr), cap total risk at 50%
            if use_funding_radar:
                macro_f = 0.5 * (ann_funding_7d[t, btc_idx] + ann_funding_7d[t, eth_idx])
                if macro_f > 0.60:
                    risk_sum = float(np.sum(target[:n_assets]))
                    if risk_sum > 0.50:
                        scale = 0.50 / risk_sum
                        target[:n_assets] *= scale
                        target[cash_idx] = 1.0 - float(np.sum(target[:n_assets]))
            last_target = target
        raw[t] = last_target

    return _stagger_weights(raw, k_days=stagger_days), stats


def analyze_crypto_continent_clock(
    sessions: CryptoSessionPanel,
    oos_start: str = "2024-01-01",
    fee_bps: float = 10.0,
) -> dict:
    """Measure real 3-continent session return anatomy + test a causal session-divergence strategy."""
    report: dict = {"date_range": [sessions.dates[0], sessions.dates[-1]], "per_coin": {}}
    oos_mask = np.array([d >= oos_start for d in sessions.dates], dtype=bool)

    for j, sym in enumerate(sessions.symbols):
        full_asia = float(np.prod(1.0 + sessions.asia_ret[:, j]) - 1.0)
        full_eu = float(np.prod(1.0 + sessions.europe_ret[:, j]) - 1.0)
        full_us = float(np.prod(1.0 + sessions.us_ret[:, j]) - 1.0)
        full_hodl = float(sessions.close[-1, j] / sessions.close[0, j] - 1.0)

        oos_asia = float(np.prod(1.0 + sessions.asia_ret[oos_mask, j]) - 1.0)
        oos_eu = float(np.prod(1.0 + sessions.europe_ret[oos_mask, j]) - 1.0)
        oos_us = float(np.prod(1.0 + sessions.us_ret[oos_mask, j]) - 1.0)

        # Causal signal: hold BTC/coin for full day t+1 ONLY if trailing 14-day US institutional
        # session return + net spot taker buying is positive (accumulation vs distribution).
        t_len = len(sessions.dates)
        strat_rets = np.zeros(t_len, dtype=float)
        in_pos = 0.0
        cost = fee_bps / 10_000.0
        for t in range(20, t_len - 1):
            us_14 = float(np.sum(sessions.us_ret[t - 13 : t + 1, j]))
            us_buy_14 = float(np.mean(sessions.us_net_buy[t - 13 : t + 1, j]))
            asia_14 = float(np.sum(sessions.asia_ret[t - 13 : t + 1, j]))
            # Accumulation signal: US session net positive OR strong positive divergence over Asia
            want = 1.0 if (us_14 > 0.0 and (us_buy_14 > -0.02 or us_14 > asia_14)) else 0.0
            tc = abs(want - in_pos) * cost
            day_ret = float(sessions.close[t + 1, j] / sessions.close[t, j] - 1.0)
            strat_rets[t + 1] = want * day_ret - tc
            in_pos = want

        eq_full = np.cumprod(1.0 + strat_rets[20:])
        dd_full = float(np.min(eq_full / np.maximum.accumulate(eq_full) - 1.0))
        eq_oos = np.cumprod(1.0 + strat_rets[oos_mask])
        dd_oos = float(np.min(eq_oos / np.maximum.accumulate(eq_oos) - 1.0))

        report["per_coin"][sym] = {
            "full_hodl_return": full_hodl,
            "full_session_compound": {"asia": full_asia, "europe": full_eu, "us": full_us},
            "oos_2024_2026_session_compound": {"asia": oos_asia, "europe": oos_eu, "us": oos_us},
            "us_accumulation_spot_full_ret": float(eq_full[-1] - 1.0),
            "us_accumulation_spot_full_maxdd": dd_full,
            "us_accumulation_spot_oos_ret": float(eq_oos[-1] - 1.0),
            "us_accumulation_spot_oos_maxdd": dd_oos,
        }
    return report
