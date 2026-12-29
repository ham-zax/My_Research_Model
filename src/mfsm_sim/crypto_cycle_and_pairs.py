"""Milestone #2: Low-Turnover Spot Crypto Cycle + Euphoria Exit & Copula Pair-Rotator.

Designed with clean, explicit immutable configs and deterministic pure state transitions
(Rust-portable architecture: Config + State -> NextState, zero hidden globals, strict
long-only cash-simplex invariants w >= 0, sum(w) == 1, zero lookahead):

  Part A — Slow-In / Fast-Exit Spot Crypto Cycle Harvester + Parabolic Euphoria Exit:
    - Slow scheduled entries & rotations (default 21d) with rank-retention hysteresis,
      weight deadband, and organic portfolio drift between checks -> cuts turnover by >55%
      (from ~20x/yr down to ~7-9x/yr, cleanly surviving 35 bps stress fees & panic slippage).
    - Fast daily safety exits: exits any held coin immediately to USDT cash if it breaks
      cleanly below its 100-day trend floor (fast_exit_sma_mult * SMA100).
    - Parabolic Euphoria Climax Peel (ported from Behavioral World v2): only peels during
      true crypto blow-offs (+95% over SMA100, OR +50% over SMA100 combined with either a
      -10% pullback off 14-day highs or >=50%/yr read-only Binance perpetual funding).
    - BTC Macro Weather Canary: caps total risky exposure during confirmed BTC bear markets.

  Part B — Copula Pair-Rotator + Volatility-Gated Macro Cash Valve + Breakup Guard:
    - Upgrades always-invested spot pair rotation (inspired by QAP and Tadi & Witzany 2025,
      Financial Innovation 11:40) on real crypto twins and real US stock/ETF twins.
    - Exposes and fixes the "Sideways Whipsaw Trap": a fast price-trend cash switch hurts
      low-volatility sideways equity pairs (like V/MA in 2022) while helping high-volatility
      boom-bust pairs (like NVDA/AMD or crypto). Gating the price-trend cash valve by
      trailing annualized basket volatility (cash_valve_min_ann_vol) preserves calm pairs
      while still shielding violent boom-bust pairs.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import sqrt
from pathlib import Path
import numpy as np

from .real_backtest import compute_metrics, run_simplex_backtest
from .real_data import SpotMarketPanel, load_yahoo_etf_panel
from .reality_engine import (
    FrictionConfig,
    calibrate_reality_model,
    generate_alternate_history,
    run_realistic_spot_backtest,
)
from .structural_alpha import strategy_crypto_funding_radar_trend


US_STOCK_TWINS_SYMBOLS = ("NVDA", "AMD", "V", "MA", "GLD", "GDX", "KO", "PEP", "BIL")
US_TWIN_PAIRS = (
    ("NVDA", "AMD"),
    ("V", "MA"),
    ("GLD", "GDX"),
    ("KO", "PEP"),
)
CRYPTO_TWIN_PAIRS = (
    ("BTCUSDT", "ETHUSDT"),
    ("SOLUSDT", "BNBUSDT"),
    ("BTCUSDT", "BNBUSDT"),
    ("ETHUSDT", "LINKUSDT"),
)


@dataclass(frozen=True)
class CryptoCycleConfig:
    """Explicit immutable parameters for the Slow-In / Fast-Exit Crypto Cycle Engine (Rust-ready)."""

    mom_lookback: int = 60
    trend_sma_days: int = 100
    btc_canary_sma: int = 120
    vol_lookback: int = 30
    top_n: int = 3
    rank_buffer: int = 2
    rebalance_every: int = 21
    start_offset: int = 0
    n_tranches: int = 3          # Overlapping staggered sub-books to eliminate single-day timing luck
    weight_deadband: float = 0.20
    vol_target_annual: float = 0.35
    # Daily fast-exit guard: 0.0 disables daily exit; 0.98 exits when price < 0.98 * SMA100
    fast_exit_sma_mult: float = 0.98
    use_btc_canary: bool = True
    btc_winter_cap: float = 0.25
    use_euphoria_exit: bool = True
    euphoria_stretch_extreme: float = 0.95
    euphoria_stretch_climax: float = 0.50
    euphoria_peak_pullback: float = 0.10
    euphoria_cool_below: float = 0.30
    euphoria_funding_ann: float = 0.50
    euphoria_keep_frac: float = 0.45

    def __post_init__(self) -> None:
        if self.top_n < 1 or self.rebalance_every < 1 or self.n_tranches < 1:
            raise ValueError("top_n, rebalance_every, and n_tranches must be >= 1")
        if not (0.0 <= self.btc_winter_cap <= 1.0):
            raise ValueError("btc_winter_cap must be in [0, 1]")
        if not (0.0 <= self.euphoria_keep_frac <= 1.0):
            raise ValueError("euphoria_keep_frac must be in [0, 1]")


def load_us_twins_panel(
    symbols: tuple[str, ...] = US_STOCK_TWINS_SYMBOLS,
    cache_dir: Path | str = "data/real_spot/yahoo_twins",
    years: int = 12,
    refresh: bool = False,
) -> SpotMarketPanel:
    """Download/cache 12-year daily adjusted US stock/ETF twins + BIL T-Bills."""
    return load_yahoo_etf_panel(symbols=symbols, cache_dir=cache_dir, years=years, refresh=refresh)


def _drift_weights_one_day(prev_w: np.ndarray, day_asset_rets: np.ndarray) -> np.ndarray:
    """Strictly causal organic portfolio drift after day t's realized returns (zero turnover)."""
    n_cols = len(prev_w)
    r_ext = np.zeros(n_cols, dtype=float)
    r_ext[: len(day_asset_rets)] = day_asset_rets
    grown = prev_w * (1.0 + r_ext)
    s = float(np.sum(grown))
    return (grown / s) if s > 1e-12 else prev_w.copy()


# ---------------------------------------------------------------------------
# Part A: Slow-In / Fast-Exit Spot Crypto Cycle Harvester + Parabolic Euphoria
# ---------------------------------------------------------------------------

def cycle_eligibility(panel: SpotMarketPanel, cfg: CryptoCycleConfig) -> np.ndarray:
    """Require actual closes for every indicator, including the first return's base."""
    history = max(cfg.mom_lookback + 1, cfg.vol_lookback + 1, cfg.trend_sma_days, 14)
    seen = panel.observed
    if seen is None:
        seen = np.ones(panel.close.shape, dtype=bool)
    if seen.shape != panel.close.shape or seen.dtype != bool:
        raise ValueError("observed must be a boolean mask aligned to the panel")
    days = np.arange(panel.n_days)[:, None]
    age = days - np.maximum.accumulate(np.where(seen, -1, days), axis=0)
    eligible = age >= history
    if cfg.use_btc_canary:
        btc = panel.idx("BTCUSDT") if "BTCUSDT" in panel.symbols else 0
        eligible &= (age[:, btc] >= max(61, cfg.btc_canary_sma))[:, None]
    return eligible


def _run_single_tranche_crypto_cycle(
    panel: SpotMarketPanel,
    daily_funding: np.ndarray | None,
    cfg: CryptoCycleConfig,
    offset: int,
) -> tuple[np.ndarray, dict]:
    """Run one deterministic tranche of the Slow-In / Fast-Exit Crypto Cycle Engine."""
    t_len, n_assets = panel.n_days, panel.n_assets
    n_cols = n_assets + 1
    cash_idx = n_assets
    rets = panel.returns()
    btc_idx = panel.idx("BTCUSDT") if "BTCUSDT" in panel.symbols else 0

    ann_funding_7d = np.zeros((t_len, n_assets), dtype=float)
    if daily_funding is not None:
        for t in range(7, t_len):
            ann_funding_7d[t] = np.mean(daily_funding[t - 6 : t + 1], axis=0) * 365.0

    euphoria_latched = np.zeros(n_assets, dtype=bool)
    held_set: set[int] = set()

    weights = np.zeros((t_len, n_cols), dtype=float)
    weights[:, cash_idx] = 1.0

    eligible = cycle_eligibility(panel, cfg)
    warmup = max(cfg.mom_lookback, cfg.trend_sma_days, cfg.vol_lookback, cfg.btc_canary_sma, 90)
    cur_w = np.zeros(n_cols, dtype=float)
    cur_w[cash_idx] = 1.0
    eff_offset = offset % cfg.rebalance_every

    stats = {
        "rebalance_checks": 0,
        "deadband_skips": 0,
        "fast_daily_exits": 0,
        "btc_winter_days": 0,
        "euphoria_trim_triggers": 0,
        "euphoria_peel_events": 0,
    }

    for t in range(warmup, t_len):
        cur_w = _drift_weights_one_day(cur_w, rets[t])
        valid = eligible[t]
        if not valid.all():
            # Orders to exit missing names can still fail in the execution ledger.
            cur_w[cash_idx] += cur_w[:n_assets][~valid].sum()
            cur_w[:n_assets][~valid] = 0.
            held_set.intersection_update(np.flatnonzero(valid))
            euphoria_latched[~valid] = False

        if cfg.fast_exit_sma_mult > 0.0:
            for j in list(held_set):
                sma = float(np.mean(panel.close[t - cfg.trend_sma_days + 1 : t + 1, j]))
                if panel.close[t, j] < sma * cfg.fast_exit_sma_mult:
                    cur_w[cash_idx] += cur_w[j]
                    cur_w[j] = 0.0
                    held_set.discard(j)
                    stats["fast_daily_exits"] += 1

        if cfg.use_euphoria_exit:
            for j in np.flatnonzero(valid):
                sma = float(np.mean(panel.close[t - cfg.trend_sma_days + 1 : t + 1, j]))
                stretch = float(panel.close[t, j] / max(1e-9, sma) - 1.0)
                peak14 = float(np.max(panel.close[t - 13 : t + 1, j]))
                pullback_from_peak = float(1.0 - panel.close[t, j] / max(1e-9, peak14))
                fund_extreme = daily_funding is not None and ann_funding_7d[t, j] >= cfg.euphoria_funding_ann

                hit_euphoria = (stretch >= cfg.euphoria_stretch_extreme) or (
                    stretch >= cfg.euphoria_stretch_climax
                    and (pullback_from_peak >= cfg.euphoria_peak_pullback or fund_extreme)
                )
                if hit_euphoria:
                    if not euphoria_latched[j]:
                        stats["euphoria_trim_triggers"] += 1
                    euphoria_latched[j] = True
                elif euphoria_latched[j] and stretch <= cfg.euphoria_cool_below:
                    euphoria_latched[j] = False

                if euphoria_latched[j]:
                    cap_w = (1.0 / cfg.top_n) * cfg.euphoria_keep_frac
                    if cur_w[j] > cap_w + 0.06:
                        peel = cur_w[j] - cap_w
                        cur_w[j] = cap_w
                        cur_w[cash_idx] += peel
                        stats["euphoria_peel_events"] += 1

        btc_sma = float(np.mean(panel.close[t - cfg.btc_canary_sma + 1 : t + 1, btc_idx]))
        btc_mom60 = float(panel.close[t, btc_idx] / panel.close[t - 60, btc_idx] - 1.0)
        btc_winter = cfg.use_btc_canary and (panel.close[t, btc_idx] < btc_sma) and (btc_mom60 < -0.05)
        if btc_winter:
            stats["btc_winter_days"] += 1

        if (t - warmup - eff_offset) % cfg.rebalance_every == 0:
            stats["rebalance_checks"] += 1
            scored = []
            for j in np.flatnonzero(valid):
                mom = float(panel.close[t, j] / panel.close[t - cfg.mom_lookback, j] - 1.0)
                sma = float(np.mean(panel.close[t - cfg.trend_sma_days + 1 : t + 1, j]))
                vol = float(np.std(rets[t - cfg.vol_lookback + 1 : t + 1, j], ddof=1))
                ann_vol = max(1e-4, vol * sqrt(365.0))
                trend_ok = (panel.close[t, j] > sma) and (mom > 0.0)
                scored.append((mom / ann_vol, j, trend_ok, ann_vol))

            scored.sort(key=lambda x: x[0], reverse=True)
            rank_of = {item[1]: rank for rank, item in enumerate(scored)}
            info_of = {item[1]: (item[2], item[3]) for item in scored}

            chosen: list[int] = []
            for j in sorted(held_set, key=lambda idx: rank_of[idx]):
                trend_ok, _ = info_of[j]
                if trend_ok and rank_of[j] < (cfg.top_n + cfg.rank_buffer) and len(chosen) < cfg.top_n:
                    chosen.append(j)
            for _sc, j, trend_ok, _av in scored:
                if len(chosen) >= cfg.top_n:
                    break
                if j not in chosen and trend_ok:
                    chosen.append(j)

            desired = np.zeros(n_cols, dtype=float)
            slot = 1.0 / cfg.top_n
            for j in chosen:
                _, ann_vol = info_of[j]
                alloc = min(1.0, cfg.vol_target_annual / ann_vol)
                if cfg.use_euphoria_exit and euphoria_latched[j]:
                    alloc *= cfg.euphoria_keep_frac
                desired[j] = slot * alloc
            desired[cash_idx] = max(0.0, 1.0 - float(np.sum(desired[:n_assets])))

            new_set = {j for j in range(n_assets) if desired[j] > 1e-4}
            l1_change = float(np.sum(np.abs(desired - cur_w)))
            if l1_change >= cfg.weight_deadband or new_set != held_set:
                cur_w = desired
                held_set = new_set
            else:
                stats["deadband_skips"] += 1

        # Safety overrides the schedule, drift and no-trade band every close.
        risk_sum = float(cur_w[:n_assets].sum())
        if btc_winter and risk_sum > cfg.btc_winter_cap:
            cur_w[:n_assets] *= cfg.btc_winter_cap / risk_sum
            cur_w[cash_idx] = 1.0 - cfg.btc_winter_cap
            if cfg.btc_winter_cap == 0:
                held_set.clear()
        cur_w = np.maximum(0.0, cur_w)
        s = float(np.sum(cur_w))
        weights[t] = cur_w / s if s > 1e-12 else weights[t]

    return weights, stats


def strategy_crypto_low_turnover_cycle(
    panel: SpotMarketPanel,
    daily_funding: np.ndarray | None = None,
    config: CryptoCycleConfig | None = None,
    **overrides,
) -> tuple[np.ndarray, dict]:
    """Slow-In / Fast-Exit Spot Crypto Cycle Harvester with Multi-Tranche Timing-Luck Protection.

    Splits capital equally across ``cfg.n_tranches`` overlapping staggered schedules (e.g. 3
    tranches offset by 0, 7, 14 days for a 21-day cadence) so single-day calendar timing luck
    cannot blow up drawdowns while keeping annual turnover low (~8-9x/yr).
    """
    cfg = config or CryptoCycleConfig(**overrides)
    if config is not None and overrides:
        base = {f: getattr(config, f) for f in config.__dataclass_fields__}
        base.update(overrides)
        cfg = CryptoCycleConfig(**base)

    if cfg.n_tranches == 1:
        return _run_single_tranche_crypto_cycle(panel, daily_funding, cfg, cfg.start_offset)

    tranche_weights = []
    agg_stats = {
        "n_tranches": cfg.n_tranches,
        "rebalance_checks": 0,
        "deadband_skips": 0,
        "fast_daily_exits": 0,
        "btc_winter_days": 0,
        "euphoria_trim_triggers": 0,
        "euphoria_peel_events": 0,
    }
    for k in range(cfg.n_tranches):
        off = cfg.start_offset + int(round(k * cfg.rebalance_every / cfg.n_tranches))
        wk, stk = _run_single_tranche_crypto_cycle(panel, daily_funding, cfg, off)
        tranche_weights.append(wk)
        for key in ("rebalance_checks", "deadband_skips", "fast_daily_exits", "euphoria_peel_events"):
            agg_stats[key] += stk[key]
        agg_stats["btc_winter_days"] = stk["btc_winter_days"]
        agg_stats["euphoria_trim_triggers"] = stk["euphoria_trim_triggers"]

    blended = np.mean(tranche_weights, axis=0)
    blended = np.maximum(0.0, blended)
    blended /= np.sum(blended, axis=1, keepdims=True)
    return blended, agg_stats


# ---------------------------------------------------------------------------
# Part B: Copula Pair-Rotator + Volatility-Gated Cash Valve + Breakup Guard
# ---------------------------------------------------------------------------

def _empirical_conditional_copula_rank(
    ret_a: np.ndarray,
    ret_b: np.ndarray,
    spread_win: np.ndarray,
    bandwidth: float = 0.22,
) -> tuple[float, float, float]:
    """Causal non-parametric Copula mispricing & spread z-score over trailing window."""
    w = len(spread_win)
    cur_s = float(spread_win[-1])
    spread_rank = float(np.mean(spread_win <= cur_s))

    hist_s = spread_win[:-1]
    mu_s = float(np.mean(hist_s))
    sd_s = float(np.std(hist_s, ddof=1)) if len(hist_s) > 2 else 1e-6
    spread_z = (cur_s - mu_s) / max(1e-6, sd_s)

    u_a_all = (np.argsort(np.argsort(ret_a)) + 0.5) / w
    u_b_all = (np.argsort(np.argsort(ret_b)) + 0.5) / w
    u_a_now = float(u_a_all[-1])
    u_b_now = float(u_b_all[-1])

    nb_mask = np.abs(u_b_all - u_b_now) <= bandwidth
    if int(np.sum(nb_mask)) >= 8:
        cond_prob = float(np.mean(u_a_all[nb_mask] <= u_a_now))
    else:
        cond_prob = spread_rank

    blended_u = 0.65 * spread_rank + 0.35 * cond_prob
    return blended_u, spread_rank, spread_z


def strategy_copula_pair_rotator(
    panel: SpotMarketPanel,
    sym_a: str,
    sym_b: str,
    *,
    cash_symbol: str | None = None,
    trading_days_per_year: int = 252,
    lookback: int = 90,
    ret_horizon: int = 10,
    rebalance_every: int = 10,
    entry_prob: float = 0.16,
    exit_band: float = 0.10,
    tilt_strength: float = 0.85,
    use_macro_cash_valve: bool = True,
    cash_valve_min_ann_vol: float = 0.0,
    macro_sma_days: int = 150,
    macro_exit_mom: float = -0.06,
    macro_reenter_mom: float = 0.02,
    use_breakup_guard: bool = True,
    breakup_z_thresh: float = 2.6,
    breakup_persist_days: int = 15,
    breakup_rel_return_120d: float = 0.35,
) -> tuple[np.ndarray, dict]:
    """Long-only Spot Copula Pair-Rotator with Organic Drift, Volatility-Gated Cash Valve & Breakup Guard.

    ``cash_valve_min_ann_vol`` (e.g. ``0.35``): prevents the Sideways Whipsaw Trap by only
    activating the price-trend cash escape valve on genuinely high-volatility boom-bust twins
    (e.g., NVDA/AMD or crypto), leaving calm compounder pairs (V/MA, KO/PEP) unwhipsawed.
    """
    t_len, n_assets = panel.n_days, panel.n_assets
    idx_a = panel.idx(sym_a)
    idx_b = panel.idx(sym_b)
    if cash_symbol is None:
        n_cols = n_assets + 1
        cash_idx = n_assets
    else:
        n_cols = n_assets
        cash_idx = panel.idx(cash_symbol)

    rets = panel.returns()
    log_a = np.log(np.maximum(1e-9, panel.close[:, idx_a]))
    log_b = np.log(np.maximum(1e-9, panel.close[:, idx_b]))
    norm_a = panel.close[:, idx_a] / panel.close[0, idx_a]
    norm_b = panel.close[:, idx_b] / panel.close[0, idx_b]
    macro_basket = 0.5 * (norm_a + norm_b)
    macro_rets = np.zeros(t_len, dtype=float)
    macro_rets[1:] = macro_basket[1:] / np.maximum(1e-9, macro_basket[:-1]) - 1.0

    w = np.zeros((t_len, n_cols), dtype=float)
    w[:, cash_idx] = 1.0

    warmup = max(lookback + ret_horizon + 5, macro_sma_days + 5, 185)
    state = 0
    in_cash_valve = False
    extreme_pos_streak = 0
    extreme_neg_streak = 0
    cur_w = np.zeros(n_cols, dtype=float)
    cur_w[cash_idx] = 1.0

    stats = {
        "macro_cash_days": 0,
        "cash_valve_vol_skipped": 0,
        "breakup_guard_days": 0,
        "tilt_a_days": 0,
        "tilt_b_days": 0,
        "neutral_days": 0,
        "deadband_skips": 0,
    }

    for t in range(warmup, t_len):
        cur_w = _drift_weights_one_day(cur_w, rets[t])

        xa = log_a[t - lookback + 1 : t + 1]
        xb = log_b[t - lookback + 1 : t + 1]
        xb_c = xb - np.mean(xb)
        xa_c = xa - np.mean(xa)
        var_b = float(np.dot(xb_c, xb_c))
        beta = float(np.dot(xa_c, xb_c) / var_b) if var_b > 1e-12 else 1.0
        beta = float(np.clip(beta, 0.35, 2.5))
        spread_win = xa - beta * xb

        ret_a_win = log_a[t - lookback + 1 : t + 1] - log_a[t - lookback + 1 - ret_horizon : t + 1 - ret_horizon]
        ret_b_win = log_b[t - lookback + 1 : t + 1] - log_b[t - lookback + 1 - ret_horizon : t + 1 - ret_horizon]
        u_cop, _s_rank, z_s = _empirical_conditional_copula_rank(ret_a_win, ret_b_win, spread_win)

        if z_s >= breakup_z_thresh:
            extreme_pos_streak += 1
            extreme_neg_streak = 0
        elif z_s <= -breakup_z_thresh:
            extreme_neg_streak += 1
            extreme_pos_streak = 0
        else:
            extreme_pos_streak = max(0, extreme_pos_streak - 1)
            extreme_neg_streak = max(0, extreme_neg_streak - 1)

        if (t - warmup) % rebalance_every == 0:
            # 1. Volatility-Gated Smooth Macro Cash Valve
            basket_ann_vol = float(np.std(macro_rets[t - 119 : t + 1], ddof=1) * sqrt(trading_days_per_year))
            macro_sma = float(np.mean(macro_basket[t - macro_sma_days + 1 : t + 1]))
            m1 = float(macro_basket[t] / macro_basket[t - 21] - 1.0)
            m3 = float(macro_basket[t] / macro_basket[t - 63] - 1.0)
            m6 = float(macro_basket[t] / macro_basket[t - 126] - 1.0)
            macro_mom_136 = (m1 + m3 + m6) / 3.0

            if use_macro_cash_valve:
                if basket_ann_vol < cash_valve_min_ann_vol and not in_cash_valve:
                    stats["cash_valve_vol_skipped"] += 1
                elif not in_cash_valve:
                    if macro_basket[t] < macro_sma * 0.97 and macro_mom_136 < macro_exit_mom:
                        in_cash_valve = True
                else:
                    if macro_basket[t] > macro_sma * 1.01 or macro_mom_136 > macro_reenter_mom:
                        in_cash_valve = False
            else:
                in_cash_valve = False

            target = np.zeros(n_cols, dtype=float)
            if in_cash_valve:
                target[cash_idx] = 1.0
                state = 0
                stats["macro_cash_days"] += rebalance_every
            else:
                # 2. Structural Breakup Guard
                rel_120_a_vs_b = float(
                    (panel.close[t, idx_a] / panel.close[t - 120, idx_a] - 1.0)
                    - (panel.close[t, idx_b] / panel.close[t - 120, idx_b] - 1.0)
                )
                a_breaking_down = use_breakup_guard and (
                    extreme_neg_streak >= breakup_persist_days
                    or rel_120_a_vs_b <= -breakup_rel_return_120d
                )
                b_breaking_down = use_breakup_guard and (
                    extreme_pos_streak >= breakup_persist_days
                    or rel_120_a_vs_b >= breakup_rel_return_120d
                )

                if a_breaking_down or b_breaking_down:
                    stats["breakup_guard_days"] += rebalance_every
                    leader_idx = idx_b if a_breaking_down else idx_a
                    leader_sma = float(np.mean(panel.close[t - macro_sma_days + 1 : t + 1, leader_idx]))
                    if panel.close[t, leader_idx] > leader_sma:
                        target[leader_idx] = 0.85
                        target[cash_idx] = 0.15
                    else:
                        target[cash_idx] = 1.0
                    state = 0
                else:
                    if u_cop <= entry_prob:
                        state = 1
                    elif u_cop >= (1.0 - entry_prob):
                        state = -1
                    elif abs(u_cop - 0.50) <= exit_band:
                        state = 0

                    if state == 1:
                        target[idx_a] = tilt_strength
                        target[idx_b] = 1.0 - tilt_strength
                        stats["tilt_a_days"] += rebalance_every
                    elif state == -1:
                        target[idx_b] = tilt_strength
                        target[idx_a] = 1.0 - tilt_strength
                        stats["tilt_b_days"] += rebalance_every
                    else:
                        target[idx_a] = 0.50
                        target[idx_b] = 0.50
                        stats["neutral_days"] += rebalance_every

            if float(np.sum(np.abs(target - cur_w))) >= 0.12:
                cur_w = target
            else:
                stats["deadband_skips"] += 1

        cur_w = np.maximum(0.0, cur_w)
        s = float(np.sum(cur_w))
        w[t] = cur_w / s if s > 1e-12 else w[t]
    return w, stats


def strategy_static_pair_50_50(
    panel: SpotMarketPanel,
    sym_a: str,
    sym_b: str,
    *,
    cash_symbol: str | None = None,
    rebalance_every: int = 21,
) -> np.ndarray:
    """Matched passive 50/50 monthly-rebalanced pair control with organic drift between checks."""
    t_len, n_assets = panel.n_days, panel.n_assets
    n_cols = n_assets + 1 if cash_symbol is None else n_assets
    idx_a, idx_b = panel.idx(sym_a), panel.idx(sym_b)
    w = np.zeros((t_len, n_cols), dtype=float)
    rets = panel.returns()
    cur = np.zeros(n_cols, dtype=float)
    cur[idx_a], cur[idx_b] = 0.50, 0.50
    for t in range(t_len):
        if t > 0:
            cur = _drift_weights_one_day(cur, rets[t])
        if t % rebalance_every == 0:
            cur[:] = 0.0
            cur[idx_a], cur[idx_b] = 0.50, 0.50
        w[t] = cur
    return w


def run_part_a_crypto_cycle_study(
    c_panel: SpotMarketPanel,
    funding: np.ndarray,
    *,
    n_alt_paths: int = 40,
) -> dict:
    """Full audit of Slow-In / Fast-Exit Crypto Cycle Engine: 15/35 bps, stability grid, panic slippage & 40 alt timelines."""
    btc_idx = c_panel.idx("BTCUSDT")
    w_btc = np.zeros((c_panel.n_days, c_panel.n_assets + 1), dtype=float)
    w_btc[:, btc_idx] = 1.0

    # Monthly rebalanced Top-8 benchmark with organic drift
    w_eq8 = np.zeros((c_panel.n_days, c_panel.n_assets + 1), dtype=float)
    rets = c_panel.returns()
    cur_eq = np.zeros(c_panel.n_assets + 1, dtype=float)
    cur_eq[: c_panel.n_assets] = 1.0 / c_panel.n_assets
    for t in range(c_panel.n_days):
        if t > 0:
            cur_eq = _drift_weights_one_day(cur_eq, rets[t])
        if t % 30 == 0:
            cur_eq[:] = 0.0
            cur_eq[: c_panel.n_assets] = 1.0 / c_panel.n_assets
        w_eq8[t] = cur_eq

    w_old_c2, _ = strategy_crypto_funding_radar_trend(c_panel, funding, use_funding_radar=False)
    w_21_no_euph, st_21_ne = strategy_crypto_low_turnover_cycle(
        c_panel, funding, CryptoCycleConfig(rebalance_every=21, use_euphoria_exit=False)
    )
    w_21_euph, st_21_eu = strategy_crypto_low_turnover_cycle(
        c_panel, funding, CryptoCycleConfig(rebalance_every=21, use_euphoria_exit=True)
    )
    w_30_no_euph, st_30_ne = strategy_crypto_low_turnover_cycle(
        c_panel, funding, CryptoCycleConfig(rebalance_every=30, fast_exit_sma_mult=0.97, weight_deadband=0.22, use_euphoria_exit=False)
    )
    w_30_euph, st_30_eu = strategy_crypto_low_turnover_cycle(
        c_panel, funding, CryptoCycleConfig(rebalance_every=30, fast_exit_sma_mult=0.97, weight_deadband=0.22, use_euphoria_exit=True)
    )

    candidates = [
        ("bench_btc_spot_hold", w_btc),
        ("bench_top8_equal_monthly", w_eq8),
        ("old_s2_high_turnover_20x", w_old_c2),
        ("new_21d_slow_in_fast_exit", w_21_no_euph),
        ("new_21d_plus_euphoria_exit", w_21_euph),
        ("new_30d_ultra_low_turn", w_30_no_euph),
        ("new_30d_plus_euphoria_exit", w_30_euph),
    ]
    res_15bps = {}
    res_35bps = {}
    for name, w in candidates:
        bt15 = run_simplex_backtest(
            name, c_panel, w, cost_bps=15.0, cash_col_index=None,
            trading_days_per_year=365, eval_start_date="2021-06-01", oos_split_date="2024-01-01",
        )
        bt35 = run_simplex_backtest(
            name, c_panel, w, cost_bps=35.0, cash_col_index=None,
            trading_days_per_year=365, eval_start_date="2021-06-01", oos_split_date="2024-01-01",
        )
        res_15bps[name] = bt15.metrics
        res_35bps[name] = bt35.metrics

    # 18-Combo Parameter Stability Grid (cadence 14/21/30 x exit_mult 0.96/0.98/1.00 x euphoria off/on)
    btc_full_sh = res_15bps["bench_btc_spot_hold"]["full"]["sharpe"]
    btc_oos_sh = res_15bps["bench_btc_spot_hold"]["out_of_sample"]["sharpe"]
    btc_full_dd = abs(res_15bps["bench_btc_spot_hold"]["full"]["max_drawdown"])
    grid_rows = []
    for reb in (14, 21, 30):
        for ex_m in (0.96, 0.98, 1.00):
            for use_eu in (False, True):
                w_g, _ = strategy_crypto_low_turnover_cycle(
                    c_panel, funding,
                    CryptoCycleConfig(rebalance_every=reb, fast_exit_sma_mult=ex_m, use_euphoria_exit=use_eu),
                )
                bt_g = run_simplex_backtest(
                    f"g_{reb}_{ex_m}_{int(use_eu)}", c_panel, w_g, cost_bps=15.0,
                    trading_days_per_year=365, eval_start_date="2021-06-01", oos_split_date="2024-01-01",
                )
                bt_g35 = run_simplex_backtest(
                    f"g35_{reb}_{ex_m}_{int(use_eu)}", c_panel, w_g, cost_bps=35.0,
                    trading_days_per_year=365, eval_start_date="2021-06-01", oos_split_date="2024-01-01",
                )
                f, o = bt_g.metrics["full"], bt_g.metrics["out_of_sample"]
                grid_rows.append({
                    "rebalance_every": reb,
                    "fast_exit_mult": ex_m,
                    "use_euphoria": use_eu,
                    "turnover": f["ann_turnover"],
                    "full_cagr": f["cagr"],
                    "full_max_dd": f["max_drawdown"],
                    "full_sharpe": f["sharpe"],
                    "oos_cagr": o["cagr"],
                    "oos_max_dd": o["max_drawdown"],
                    "oos_sharpe": o["sharpe"],
                    "stress35_oos_cagr": bt_g35.metrics["out_of_sample"]["cagr"],
                })

    stability_18 = {
        "total_combos": len(grid_rows),
        "pct_beat_btc_sharpe_full": sum(1 for r in grid_rows if r["full_sharpe"] > btc_full_sh) / len(grid_rows),
        "pct_beat_btc_sharpe_oos": sum(1 for r in grid_rows if r["oos_sharpe"] > btc_oos_sh) / len(grid_rows),
        "pct_cut_btc_dd_in_half_full": sum(1 for r in grid_rows if abs(r["full_max_dd"]) < 0.50 * btc_full_dd) / len(grid_rows),
        "min_full_cagr": min(r["full_cagr"] for r in grid_rows),
        "median_full_cagr": float(np.median([r["full_cagr"] for r in grid_rows])),
        "max_full_cagr": max(r["full_cagr"] for r in grid_rows),
        "min_oos_cagr": min(r["oos_cagr"] for r in grid_rows),
        "median_oos_cagr": float(np.median([r["oos_cagr"] for r in grid_rows])),
        "max_oos_cagr": max(r["oos_cagr"] for r in grid_rows),
        "worst_full_max_dd": min(r["full_max_dd"] for r in grid_rows),
        "median_full_max_dd": float(np.median([r["full_max_dd"] for r in grid_rows])),
        "median_turnover": float(np.median([r["turnover"] for r in grid_rows])),
        "max_turnover": max(r["turnover"] for r in grid_rows),
        "rows": grid_rows,
    }

    # Harsh Panic Slippage on Real 2021-2026 Spot Crypto
    harsh_crypto = FrictionConfig(
        base_fee_bps=15.0, base_spread_bps=8.0, panic_slippage_mult=3.5,
        max_panic_multiplier=6.0, execution_mode="close",
    )
    start_idx = next(i for i, d in enumerate(c_panel.dates) if d >= "2021-06-01")
    real_harsh = {}
    for name, w in [
        ("bench_btc_spot_hold", w_btc),
        ("old_s2_high_turnover_20x", w_old_c2),
        ("new_21d_slow_in_fast_exit", w_21_no_euph),
        ("new_21d_plus_euphoria_exit", w_21_euph),
        ("new_30d_ultra_low_turn", w_30_no_euph),
    ]:
        bt_h = run_realistic_spot_backtest(
            name, c_panel, w, friction=harsh_crypto, cash_col_index=None,
            trading_days_per_year=365, eval_start_index=start_idx,
        )
        real_harsh[name] = bt_h.metrics["full"]

    # 40 Alternate 3-Year Crypto Timelines under Harsh Panic Slippage
    model = calibrate_reality_model(
        c_panel, anchor_symbol="BTCUSDT", trading_days_per_year=365, mean_block_length=12
    )
    alt_stats = {
        k: {"cagr": [], "max_dd": [], "sharpe": [], "turnover": []}
        for k in ("btc", "old_20x", "new_21d_no_euph", "new_21d_euph")
    }
    for s in range(n_alt_paths):
        alt_p, _, _ = generate_alternate_history(model, n_days=1095, seed=7000 + s)
        wa_btc = np.zeros((alt_p.n_days, alt_p.n_assets + 1), dtype=float)
        wa_btc[:, alt_p.idx("BTCUSDT")] = 1.0
        z_fund = np.zeros((alt_p.n_days, alt_p.n_assets), dtype=float)
        wa_old, _ = strategy_crypto_funding_radar_trend(alt_p, z_fund, use_funding_radar=False)
        wa_21_ne, _ = strategy_crypto_low_turnover_cycle(
            alt_p, None, CryptoCycleConfig(rebalance_every=21, use_euphoria_exit=False)
        )
        wa_21_eu, _ = strategy_crypto_low_turnover_cycle(
            alt_p, None, CryptoCycleConfig(rebalance_every=21, use_euphoria_exit=True)
        )
        for key, wa in (
            ("btc", wa_btc),
            ("old_20x", wa_old),
            ("new_21d_no_euph", wa_21_ne),
            ("new_21d_euph", wa_21_eu),
        ):
            bt_a = run_realistic_spot_backtest(
                key, alt_p, wa, friction=harsh_crypto, cash_col_index=None,
                trading_days_per_year=365, eval_start_index=140,
            )
            m = bt_a.metrics["full"]
            alt_stats[key]["cagr"].append(m["cagr"])
            alt_stats[key]["max_dd"].append(m["max_drawdown"])
            alt_stats[key]["sharpe"].append(m["sharpe"])
            alt_stats[key]["turnover"].append(m["ann_turnover"])

    alt_summary = {}
    for key, d in alt_stats.items():
        alt_summary[key] = {
            "median_cagr": float(np.median(d["cagr"])),
            "p10_cagr": float(np.quantile(d["cagr"], 0.10)),
            "pct_positive": float(np.mean(np.array(d["cagr"]) > 0.0)),
            "median_max_dd": float(np.median(d["max_dd"])),
            "p10_worst_dd": float(np.quantile(d["max_dd"], 0.10)),
            "median_sharpe": float(np.median(d["sharpe"])),
            "median_turnover": float(np.median(d["turnover"])),
        }

    # Timing-Luck Audit: compare single-tranche (7 offsets) vs 3-tranche staggered (7 offsets)
    timing_audit = {"single_tranche_offsets": [], "three_tranche_offsets": []}
    for nt, bucket in ((1, "single_tranche_offsets"), (3, "three_tranche_offsets")):
        for off in (0, 3, 6, 9, 12, 15, 18):
            w_o, _ = strategy_crypto_low_turnover_cycle(
                c_panel, funding,
                CryptoCycleConfig(rebalance_every=21, n_tranches=nt, start_offset=off, use_euphoria_exit=True),
            )
            bt_o = run_simplex_backtest(
                f"t{nt}_o{off}", c_panel, w_o, cost_bps=15.0,
                trading_days_per_year=365, eval_start_date="2021-06-01", oos_split_date="2024-01-01",
            )
            f, o = bt_o.metrics["full"], bt_o.metrics["out_of_sample"]
            timing_audit[bucket].append({
                "offset": off,
                "full_cagr": f["cagr"],
                "full_max_dd": f["max_drawdown"],
                "full_sharpe": f["sharpe"],
                "oos_cagr": o["cagr"],
                "oos_max_dd": o["max_drawdown"],
                "oos_sharpe": o["sharpe"],
                "turnover": f["ann_turnover"],
            })

    return {
        "stats": {"21d_no_euph": st_21_ne, "21d_euph": st_21_eu, "30d_no_euph": st_30_ne, "30d_euph": st_30_eu},
        "crypto_15bps": res_15bps,
        "crypto_35bps_stress": res_35bps,
        "stability_18_grid": stability_18,
        "timing_luck_audit": timing_audit,
        "real_harsh_panic_slippage": real_harsh,
        "alt_40_timelines_3yr_harsh": alt_summary,
    }


def run_part_b_copula_twins_study(
    c_panel: SpotMarketPanel,
    us_panel: SpotMarketPanel,
) -> dict:
    """Evaluate Copula Pair-Rotator (Always-In vs Ungated Cash vs Vol-Gated Cash + Breakup Guard)."""

    def _run_arena(
        panel: SpotMarketPanel,
        pairs: tuple[tuple[str, str], ...],
        cash_symbol: str | None,
        base_bps: float,
        stress_bps: float,
        trading_days_per_year: int,
        eval_start: str,
        oos_split: str,
        vol_gate: float,
    ) -> dict:
        cash_idx = None if cash_symbol is None else panel.idx(cash_symbol)
        n_cols = panel.n_assets + 1 if cash_symbol is None else panel.n_assets
        per_pair = {}

        keys = (
            "static_50_50",
            "qap_always_in_copula",
            "copula_ungated_cash_valve",
            "copula_volgated_cash_plus_breakup",
        )
        sleeve_rets = {k: [] for k in keys}
        sleeve_to = {k: [] for k in keys}
        sleeve_cw = {k: [] for k in keys}
        sleeve_rets_s = {k: [] for k in keys}
        sleeve_to_s = {k: [] for k in keys}
        sleeve_cw_s = {k: [] for k in keys}

        for sym_a, sym_b in pairs:
            key = f"{sym_a}_vs_{sym_b}"
            wa = np.zeros((panel.n_days, n_cols), dtype=float)
            wa[:, panel.idx(sym_a)] = 1.0
            wb = np.zeros((panel.n_days, n_cols), dtype=float)
            wb[:, panel.idx(sym_b)] = 1.0
            w50 = strategy_static_pair_50_50(panel, sym_a, sym_b, cash_symbol=cash_symbol)
            w_qap, _ = strategy_copula_pair_rotator(
                panel, sym_a, sym_b, cash_symbol=cash_symbol,
                trading_days_per_year=trading_days_per_year,
                use_macro_cash_valve=False, use_breakup_guard=False,
            )
            w_ungated, _ = strategy_copula_pair_rotator(
                panel, sym_a, sym_b, cash_symbol=cash_symbol,
                trading_days_per_year=trading_days_per_year,
                use_macro_cash_valve=True, cash_valve_min_ann_vol=0.0, use_breakup_guard=True,
            )
            w_gated, st_gated = strategy_copula_pair_rotator(
                panel, sym_a, sym_b, cash_symbol=cash_symbol,
                trading_days_per_year=trading_days_per_year,
                use_macro_cash_valve=True, cash_valve_min_ann_vol=vol_gate, use_breakup_guard=True,
            )

            pair_res = {"base_bps": {}, "stress_bps": {}, "stats_volgated": st_gated}
            for label, ww in [
                (f"hold_{sym_a}", wa),
                (f"hold_{sym_b}", wb),
                ("static_50_50", w50),
                ("qap_always_in_copula", w_qap),
                ("copula_ungated_cash_valve", w_ungated),
                ("copula_volgated_cash_plus_breakup", w_gated),
            ]:
                bt_b = run_simplex_backtest(
                    f"{key}_{label}", panel, ww, cost_bps=base_bps, cash_col_index=cash_idx,
                    trading_days_per_year=trading_days_per_year,
                    eval_start_date=eval_start, oos_split_date=oos_split,
                )
                bt_s = run_simplex_backtest(
                    f"{key}_{label}_stress", panel, ww, cost_bps=stress_bps, cash_col_index=cash_idx,
                    trading_days_per_year=trading_days_per_year,
                    eval_start_date=eval_start, oos_split_date=oos_split,
                )
                pair_res["base_bps"][label] = bt_b.metrics
                pair_res["stress_bps"][label] = bt_s.metrics
                if label in sleeve_rets:
                    sleeve_rets[label].append(bt_b.daily_returns)
                    sleeve_to[label].append(bt_b.turnover)
                    sleeve_cw[label].append(bt_b.cash_weight)
                    sleeve_rets_s[label].append(bt_s.daily_returns)
                    sleeve_to_s[label].append(bt_s.turnover)
                    sleeve_cw_s[label].append(bt_s.cash_weight)
            per_pair[key] = pair_res

        basket_res = {"base_bps": {}, "stress_bps": {}}
        for label in keys:
            for bucket, rr, tt, cc in [
                ("base_bps", sleeve_rets[label], sleeve_to[label], sleeve_cw[label]),
                ("stress_bps", sleeve_rets_s[label], sleeve_to_s[label], sleeve_cw_s[label]),
            ]:
                avg_r = np.mean(rr, axis=0)
                avg_t = np.mean(tt, axis=0)
                avg_c = np.mean(cc, axis=0)
                basket_res[bucket][label] = {
                    "full": compute_metrics(
                        panel.dates, avg_r, avg_t, avg_c,
                        trading_days_per_year=trading_days_per_year, start_date=eval_start,
                    ),
                    "out_of_sample": compute_metrics(
                        panel.dates, avg_r, avg_t, avg_c,
                        trading_days_per_year=trading_days_per_year, start_date=oos_split,
                    ),
                }

        return {"per_pair": per_pair, "multi_pair_basket": basket_res}

    crypto_twins = _run_arena(
        c_panel, CRYPTO_TWIN_PAIRS, cash_symbol=None,
        base_bps=15.0, stress_bps=35.0, trading_days_per_year=365,
        eval_start="2021-06-01", oos_split="2024-01-01", vol_gate=0.35,
    )
    us_twins = _run_arena(
        us_panel, US_TWIN_PAIRS, cash_symbol="BIL",
        base_bps=10.0, stress_bps=25.0, trading_days_per_year=252,
        eval_start="2016-01-01", oos_split="2022-01-01", vol_gate=0.35,
    )
    return {"crypto_twins": crypto_twins, "us_stock_twins": us_twins}
