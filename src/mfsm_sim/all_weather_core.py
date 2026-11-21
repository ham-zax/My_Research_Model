"""Milestone #1: All-Weather Core Torture Tests, VIX-Guarded Pension Blend & Indian NSE Arena.

Implements:
  1. Parameter-stability & rebalance-offset heatmaps on Survivor #1 (Canary Crash-Shield +
     Read-Only Options Airbag) to verify wide, smooth performance plateaus with zero overfitting.
  2. VIX-Guarded Month-End Pension Rebalancer (plugging crisis-spike equity buys) +
     correlation analysis + All-Weather Core Blend under both standard MOC and harsh
     next-open gap + panic-slippage friction.
  3. Fresh 3rd real market validation: Indian NSE Spot ETFs (`.NS` via Yahoo Finance) with
     transparent split-glitch repair, realistic Indian delivery + STT costs (20 bps & 35 bps),
     pure domestic vs. NSE-listed global universes, India VIX & USD/INR FII-flight radars,
     and strictly timezone-lagged US TIP global liquidity canary.

All execution remains strictly 100% long-only spot cash (w >= 0, sum(w) == 1).
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from math import sqrt
from pathlib import Path
import numpy as np

from .real_backtest import BacktestResult, compute_metrics, run_simplex_backtest
from .real_data import SpotMarketPanel, _fetch_yahoo_symbol
from .real_strategies import _momentum_13612, _stagger_weights, strategy_buy_and_hold
from .reality_engine import FrictionConfig, run_realistic_spot_backtest, slice_panel_from_date
from .structural_alpha import strategy_haa_with_vix_and_overnight
from .structural_data import VolatilityRadarPanel


INDIA_DOMESTIC_OFFENSIVE = (
    "NIFTYBEES.NS",
    "JUNIORBEES.NS",
    "BANKBEES.NS",
    "PSUBNKBEES.NS",
    "INFRABEES.NS",
    "CONSUMBEES.NS",
    "CPSEETF.NS",
    "GOLDBEES.NS",
)
INDIA_GLOBAL_ON_NSE_OFFENSIVE = INDIA_DOMESTIC_OFFENSIVE + ("MON100.NS",)
INDIA_ETF_UNIVERSE = INDIA_GLOBAL_ON_NSE_OFFENSIVE + ("LIQUIDBEES.NS",)


@dataclass(frozen=True)
class IndiaMacroRadarPanel:
    """Strictly causal daily read-only macro weather radar aligned to Indian NSE dates."""

    dates: tuple[str, ...]
    india_vix: np.ndarray        # ^INDIAVIX close on NSE day t
    usd_inr: np.ndarray          # INR=X rate available on day t (strictly <= date t)
    us_tip_lagged: np.ndarray    # US TIP adj_close strictly from US date < NSE date t (zero TZ lookahead)


def sanitize_yahoo_split_glitches(
    rows: list[dict],
    symbol: str,
    max_island_days: int = 3,
    factors: tuple[float, ...] = (10.0, 100.0, 5.0, 20.0),
) -> tuple[list[dict], list[dict]]:
    """Repair known 1-to-3-day power-of-10 Yahoo split-adjustment islands transparently.

    On Indian NSE ETFs (e.g., Nippon India 10:1 and 100:1 face-value splits in Dec 2019,
    MON100 10:1 split in Jun 2021), Yahoo Finance occasionally leaves 1-2 trading days
    double-divided by the split ratio right before snapping back. This function detects
    exact temporary drop-and-snapback islands (within +/-18% of an integer split factor)
    and multiplies those bars back by the exact factor, returning a complete audit log.
    """
    cleaned = [dict(r) for r in rows]
    repairs: list[dict] = []
    n = len(cleaned)
    i = 1
    while i < n - 1:
        prev_adj = float(cleaned[i - 1]["adj_close"])
        cur_adj = float(cleaned[i]["adj_close"])
        if prev_adj <= 0 or cur_adj <= 0:
            i += 1
            continue
        drop_ratio = prev_adj / cur_adj
        matched_factor = None
        for f in factors:
            if abs(drop_ratio / f - 1.0) <= 0.18:
                matched_factor = f
                break
        if matched_factor is None:
            i += 1
            continue

        # Verify that price snaps back by the same factor within max_island_days
        snap_end = None
        for k in range(i + 1, min(n, i + max_island_days + 1)):
            next_adj = float(cleaned[k]["adj_close"])
            if next_adj > 0 and abs((next_adj / cur_adj) / matched_factor - 1.0) <= 0.18:
                snap_end = k
                break

        if snap_end is not None:
            repaired_dates = []
            for j in range(i, snap_end):
                for fld in ("adj_close", "close", "open", "high", "low"):
                    cleaned[j][fld] = float(cleaned[j][fld]) * matched_factor
                repaired_dates.append(cleaned[j]["date"])
            repairs.append({
                "symbol": symbol,
                "dates": repaired_dates,
                "factor_applied": matched_factor,
            })
            i = snap_end + 1
        else:
            i += 1
    return cleaned, repairs


def load_india_nse_panel(
    symbols: tuple[str, ...] = INDIA_ETF_UNIVERSE,
    cache_dir: Path | str = "data/real_spot/yahoo_india_nse",
    us_cache_dir: Path | str = "data/real_spot/yahoo_etfs",
    years: int = 12,
    refresh: bool = False,
) -> tuple[SpotMarketPanel, IndiaMacroRadarPanel, list[dict]]:
    """Download/cache Indian NSE ETFs + ^INDIAVIX + INR=X + strictly lagged US TIP."""
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    series: dict[str, dict[str, dict]] = {}
    all_repairs: list[dict] = []

    for sym in symbols:
        path = cache / f"{sym}.json"
        if path.exists() and not refresh:
            rows = json.loads(path.read_text(encoding="utf-8"))
        else:
            rows = _fetch_yahoo_symbol(sym, years=years)
            path.write_text(json.dumps(rows), encoding="utf-8")
        cleaned, repairs = sanitize_yahoo_split_glitches(rows, sym)
        all_repairs.extend(repairs)
        series[sym] = {r["date"]: r for r in cleaned}

    common_dates = sorted(set.intersection(*(set(m.keys()) for m in series.values())))
    if len(common_dates) < 252:
        raise ValueError(f"insufficient aligned NSE trading days: {len(common_dates)}")

    t_len, n_assets = len(common_dates), len(symbols)
    close = np.empty((t_len, n_assets), dtype=float)
    raw_close = np.empty((t_len, n_assets), dtype=float)
    op = np.empty((t_len, n_assets), dtype=float)
    hi = np.empty((t_len, n_assets), dtype=float)
    lo = np.empty((t_len, n_assets), dtype=float)
    vol = np.empty((t_len, n_assets), dtype=float)

    for j, sym in enumerate(symbols):
        by_date = series[sym]
        for i, day in enumerate(common_dates):
            r = by_date[day]
            close[i, j] = r["adj_close"]
            raw_close[i, j] = r["close"]
            op[i, j] = r["open"]
            hi[i, j] = r["high"]
            lo[i, j] = r["low"]
            vol[i, j] = r["volume"]

    panel = SpotMarketPanel(
        name="yahoo_india_nse_etfs_daily",
        symbols=tuple(symbols),
        dates=tuple(common_dates),
        close=close,
        raw_close=raw_close,
        open=op,
        high=hi,
        low=lo,
        volume=vol,
        taker_buy_volume=None,
    )

    # Load read-only ^INDIAVIX and INR=X
    aux: dict[str, dict[str, float]] = {}
    for sym, fname in (("%5EINDIAVIX", "INDIAVIX"), ("INR=X", "USDINR")):
        path = cache / f"{fname}.json"
        if path.exists() and not refresh:
            rows = json.loads(path.read_text(encoding="utf-8"))
        else:
            rows = _fetch_yahoo_symbol(sym, years=years)
            path.write_text(json.dumps(rows), encoding="utf-8")
        aux[fname] = {r["date"]: float(r["close"]) for r in rows}

    # Load cached US TIP and align STRICTLY to us_date < india_date (zero timezone lookahead!)
    tip_path = Path(us_cache_dir) / "TIP.json"
    if tip_path.exists() and not refresh:
        tip_rows = json.loads(tip_path.read_text(encoding="utf-8"))
    else:
        tip_rows = _fetch_yahoo_symbol("TIP", years=years)
    tip_sorted = sorted((r["date"], float(r["adj_close"])) for r in tip_rows)

    india_vix = np.empty(t_len, dtype=float)
    usd_inr = np.empty(t_len, dtype=float)
    us_tip_lagged = np.empty(t_len, dtype=float)

    last_iv, last_fx = 15.0, 62.0
    tip_ptr = 0
    last_tip = tip_sorted[0][1] if tip_sorted else 100.0
    for i, day in enumerate(common_dates):
        if day in aux["INDIAVIX"]:
            last_iv = aux["INDIAVIX"][day]
        if day in aux["USDINR"]:
            last_fx = aux["USDINR"][day]
        # Advance US TIP strictly while us_date < india_date (US close occurs at ~2 AM IST next day)
        while tip_ptr < len(tip_sorted) and tip_sorted[tip_ptr][0] < day:
            last_tip = tip_sorted[tip_ptr][1]
            tip_ptr += 1
        india_vix[i] = last_iv
        usd_inr[i] = last_fx
        us_tip_lagged[i] = last_tip

    radar = IndiaMacroRadarPanel(
        dates=tuple(common_dates),
        india_vix=india_vix,
        usd_inr=usd_inr,
        us_tip_lagged=us_tip_lagged,
    )
    return panel, radar, all_repairs


def strategy_haa_generalized(
    panel: SpotMarketPanel,
    radar: VolatilityRadarPanel | None = None,
    *,
    offensive_symbols: tuple[str, ...] = ("SPY", "QQQ", "IWM", "EFA", "EEM", "GLD", "XLK", "XLE"),
    defensive_symbols: tuple[str, ...] = ("IEF", "BIL"),
    canary_symbols: tuple[str, ...] = ("TIP",),
    canary_mode: str = "all",   # "all" (strict) | "any" (loose)
    cash_symbol: str = "BIL",
    top_n: int = 3,
    rebalance_every: int = 21,
    start_offset: int = 0,
    stagger_days: int = 5,
    use_vix_radar: bool = True,
    vix_panic_ratio: float = 1.02,
    vix_panic_cut: float = 0.50,
) -> np.ndarray:
    """Generalized Survivor #1 for parameter-stability, offset, and canary-robustness audits."""
    t_len, n = panel.n_days, panel.n_assets
    off_idx = [panel.idx(s) for s in offensive_symbols]
    def_idx = [panel.idx(s) for s in defensive_symbols]
    can_idx = [panel.idx(s) for s in canary_symbols]
    cash_idx = panel.idx(cash_symbol)
    ratio = radar.term_ratio if (use_vix_radar and radar is not None) else None

    raw = np.zeros((t_len, n), dtype=float)
    raw[:, cash_idx] = 1.0
    last_target = np.zeros(n, dtype=float)
    last_target[cash_idx] = 1.0
    offset = start_offset % max(1, rebalance_every)

    for t in range(252, t_len):
        if (t - 252 - offset) % rebalance_every == 0:
            scores = _momentum_13612(panel.close, t)
            best_def = max(def_idx, key=lambda idx: scores[idx])
            if canary_mode == "any":
                canary_ok = any(scores[c] > 0.0 for c in can_idx)
            else:
                canary_ok = all(scores[c] > 0.0 for c in can_idx)

            target = np.zeros(n, dtype=float)
            if canary_ok:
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
        if ratio is not None and vix_panic_cut > 0.0:
            r3 = float(np.mean(ratio[t - 2 : t + 1]))
            if r3 > vix_panic_ratio:
                scale = 1.0 - vix_panic_cut
                for j in range(n):
                    if j != cash_idx and j not in def_idx:
                        day_w[j] *= scale
                day_w[cash_idx] = max(0.0, 1.0 - float(np.sum(day_w[np.arange(n) != cash_idx])))
        raw[t] = day_w

    return _stagger_weights(raw, k_days=stagger_days)


def strategy_vix_guarded_pension(
    panel: SpotMarketPanel,
    radar: VolatilityRadarPanel,
    *,
    stock_symbol: str = "SPY",
    bond_symbol: str = "TLT",
    cash_symbol: str = "BIL",
    window_days: int = 4,
    drift_threshold: float = 0.025,
    vix_ratio_veto: float = 1.02,
    vix_level_veto: float = 32.0,
    veto_bonds_too: bool = False,
) -> tuple[np.ndarray, dict]:
    """Harvey et al. (2025) Month-End Pension Rebalancer with Causal Options Crisis Veto.

    Execution rule: MUST be executed via Market-on-Close (MOC) before the bell.
    Crisis protection: when options dealers are in full panic/backwardation on the decision
    day (3-day VIX/VIX3M > vix_ratio_veto OR VIX > vix_level_veto), veto buying equities
    into a crash tornado and remain parked in T-Bills (BIL).
    """
    t_len, n = panel.n_days, panel.n_assets
    s_idx = panel.idx(stock_symbol)
    b_idx = panel.idx(bond_symbol)
    c_idx = panel.idx(cash_symbol)

    ym = [d[:7] for d in panel.dates]
    month_positions: dict[str, list[int]] = {}
    for i, key in enumerate(ym):
        month_positions.setdefault(key, []).append(i)

    w = np.zeros((t_len, n), dtype=float)
    w[:, c_idx] = 1.0
    stats = {
        "stock_buy_windows": 0,
        "bond_buy_windows": 0,
        "vetoed_stock_windows": 0,
        "vetoed_bond_windows": 0,
        "skipped_windows": 0,
    }

    for key in sorted(month_positions.keys()):
        days = month_positions[key]
        if len(days) < window_days + 5:
            continue
        entry_decision_day = days[-window_days - 1]
        period_start_day = days[0]
        if period_start_day == 0 or entry_decision_day <= period_start_day:
            continue

        stock_ret = float(panel.close[entry_decision_day, s_idx] / panel.close[period_start_day, s_idx] - 1.0)
        bond_ret = float(panel.close[entry_decision_day, b_idx] / panel.close[period_start_day, b_idx] - 1.0)
        spread = stock_ret - bond_ret

        r3 = float(np.mean(radar.term_ratio[max(0, entry_decision_day - 2) : entry_decision_day + 1]))
        vix_now = float(radar.vix[entry_decision_day])
        in_panic = (r3 > vix_ratio_veto) or (vix_now > vix_level_veto)

        hold_decision_days = days[-window_days - 1 : -1]
        if spread >= drift_threshold:
            if veto_bonds_too and in_panic:
                stats["vetoed_bond_windows"] += 1
            else:
                stats["bond_buy_windows"] += 1
                for d_idx in hold_decision_days:
                    w[d_idx, c_idx] = 0.0
                    w[d_idx, b_idx] = 1.0
        elif spread <= -drift_threshold:
            if in_panic:
                stats["vetoed_stock_windows"] += 1
            else:
                stats["stock_buy_windows"] += 1
                for d_idx in hold_decision_days:
                    w[d_idx, c_idx] = 0.0
                    w[d_idx, s_idx] = 1.0
        else:
            stats["skipped_windows"] += 1

    return w, stats


def strategy_india_crash_shield(
    panel: SpotMarketPanel,
    radar: IndiaMacroRadarPanel,
    *,
    offensive_symbols: tuple[str, ...] = INDIA_DOMESTIC_OFFENSIVE,
    safe_symbols: tuple[str, ...] = ("LIQUIDBEES.NS",),
    cash_symbol: str = "LIQUIDBEES.NS",
    canary_mode: str = "india_stress",  # "none" | "india_stress" | "global_tip" | "dual_india_tip"
    top_n: int = 3,
    rebalance_every: int = 21,
    start_offset: int = 0,
    stagger_days: int = 5,
    use_india_vix_airbag: bool = True,
    vix_spike_mult: float = 1.35,
    vix_abs_panic: float = 26.0,
    airbag_cut: float = 0.50,
    fx_flight_63d: float = 0.035,
) -> np.ndarray:
    """Crash-Shield Momentum adapted cleanly to Indian NSE Spot ETFs (zero US magic numbers).

    Canary modes:
      - ``none``: Pure trend + cash floor (top_n offensive NSE ETFs beating LIQUIDBEES; empty
        slots sit in LIQUIDBEES or GOLDBEES if gold beats cash).
      - ``india_stress``: Purely domestic + Rupee FII-flight shield: if USD/INR surges rapidly
        (> fx_flight_63d over 3m = foreign FII outflows) AND NIFTYBEES 1-3-6-12 momentum <= cash,
        go 100% defensive (best of GOLDBEES or LIQUIDBEES).
      - ``global_tip``: Uses strictly timezone-lagged US TIP (us_date < india_date) as the exact
        same global liquidity/inflation canary as Survivor #1.
      - ``dual_india_tip``: Defensive if EITHER lagged US TIP <= 0 OR domestic FII/NIFTY stress trips.

    Airbag (optional):
      - Read-only India VIX (``^INDIAVIX``) spike detector: if 3-day avg India VIX > vix_spike_mult *
        60-day avg India VIX AND > vix_abs_panic (or > 32), dial equity slots down into LIQUIDBEES
        (keeping Gold/Cash untouched!).
    """
    t_len, n = panel.n_days, panel.n_assets
    off_idx = [panel.idx(s) for s in offensive_symbols]
    safe_idx = [panel.idx(s) for s in safe_symbols]
    cash_idx = panel.idx(cash_symbol)
    nifty_idx = panel.idx("NIFTYBEES.NS")

    # Precompute strictly causal lagged US TIP 1-3-6-12 momentum on NSE calendar
    tip = radar.us_tip_lagged
    tip_mom = np.zeros(t_len, dtype=float)
    for t in range(252, t_len):
        r1 = tip[t] / tip[t - 21] - 1.0
        r3 = tip[t] / tip[t - 63] - 1.0
        r6 = tip[t] / tip[t - 126] - 1.0
        r12 = tip[t] / tip[t - 252] - 1.0
        tip_mom[t] = 0.25 * (r1 + r3 + r6 + r12)

    raw = np.zeros((t_len, n), dtype=float)
    raw[:, cash_idx] = 1.0
    last_target = np.zeros(n, dtype=float)
    last_target[cash_idx] = 1.0
    offset = start_offset % max(1, rebalance_every)

    for t in range(252, t_len):
        if (t - 252 - offset) % rebalance_every == 0:
            scores = _momentum_13612(panel.close, t)
            best_safe = max(safe_idx, key=lambda idx: scores[idx])

            fx_63 = float(radar.usd_inr[t] / max(1e-9, radar.usd_inr[t - 63]) - 1.0)
            nifty_weak = scores[nifty_idx] <= scores[cash_idx]
            india_stress_tripped = (fx_63 >= fx_flight_63d and nifty_weak) or (
                scores[nifty_idx] < -0.05
            )
            global_tip_tripped = tip_mom[t] <= 0.0

            if canary_mode == "none":
                risk_on = True
            elif canary_mode == "india_stress":
                risk_on = not india_stress_tripped
            elif canary_mode == "global_tip":
                risk_on = not global_tip_tripped
            elif canary_mode == "dual_india_tip":
                risk_on = (not india_stress_tripped) and (not global_tip_tripped)
            else:
                raise ValueError(f"unknown canary_mode: {canary_mode}")

            target = np.zeros(n, dtype=float)
            if risk_on:
                ranked = sorted(off_idx, key=lambda idx: scores[idx], reverse=True)[:top_n]
                slot = 1.0 / top_n
                for idx in ranked:
                    if scores[idx] > scores[cash_idx] and scores[idx] > 0.0:
                        target[idx] += slot
                    else:
                        target[best_safe] += slot
            else:
                target[best_safe] = 1.0
            last_target = target

        day_w = last_target.copy()
        if use_india_vix_airbag and airbag_cut > 0.0:
            iv3 = float(np.mean(radar.india_vix[t - 2 : t + 1]))
            iv60 = float(np.mean(radar.india_vix[t - 59 : t + 1]))
            vix_panic = (iv3 > vix_spike_mult * max(1.0, iv60) and iv3 > vix_abs_panic) or (iv3 > 32.0)
            if vix_panic:
                scale = 1.0 - airbag_cut
                for j in range(n):
                    if j != cash_idx and j not in safe_idx:
                        day_w[j] *= scale
                day_w[cash_idx] = max(0.0, 1.0 - float(np.sum(day_w[np.arange(n) != cash_idx])))
        raw[t] = day_w

    return _stagger_weights(raw, k_days=stagger_days)


def run_survivor1_stability_audit(
    panel: SpotMarketPanel,
    radar: VolatilityRadarPanel,
    cost_bps: float = 10.0,
) -> dict:
    """Comprehensive parameter-stability, rebalance-offset, and canary-robustness audit."""
    bil_idx = panel.idx("BIL")
    spy_bt = run_simplex_backtest(
        "SPY", panel, strategy_buy_and_hold(panel, "SPY"),
        cost_bps=cost_bps, cash_col_index=bil_idx,
        eval_start_date="2016-01-01", oos_split_date="2022-01-01",
    )
    spy_full_sharpe = spy_bt.metrics["full"]["sharpe"]
    spy_full_dd = spy_bt.metrics["full"]["max_drawdown"]
    spy_oos_sharpe = spy_bt.metrics["out_of_sample"]["sharpe"]
    spy_oos_dd = spy_bt.metrics["out_of_sample"]["max_drawdown"]

    def _eval(label: str, w: np.ndarray) -> dict:
        bt = run_simplex_backtest(
            label, panel, w, cost_bps=cost_bps, cash_col_index=bil_idx,
            eval_start_date="2016-01-01", oos_split_date="2022-01-01",
        )
        f, o = bt.metrics["full"], bt.metrics["out_of_sample"]
        neg_yrs = sum(1 for v in f["annual_returns"].values() if v < 0.0)
        return {
            "label": label,
            "full_cagr": f["cagr"],
            "full_max_dd": f["max_drawdown"],
            "full_sharpe": f["sharpe"],
            "full_calmar": f["calmar"],
            "neg_years_11": neg_yrs,
            "oos_cagr": o["cagr"],
            "oos_max_dd": o["max_drawdown"],
            "oos_sharpe": o["sharpe"],
            "turnover": f["ann_turnover"],
            "y2022": f["annual_returns"].get("2022", 0.0),
            "y2026": f["annual_returns"].get("2026", 0.0),
        }

    # 1. Core Cadence x Top-N Heatmap (16 combinations)
    cadence_grid = []
    for reb in (15, 21, 30, 42):
        for top_n in (2, 3, 4, 5):
            w = strategy_haa_generalized(
                panel, radar, rebalance_every=reb, top_n=top_n,
                stagger_days=5, use_vix_radar=True, vix_panic_ratio=1.02, vix_panic_cut=0.50,
            )
            cadence_grid.append({"rebalance_every": reb, "top_n": top_n, **_eval(f"reb{reb}_n{top_n}", w)})

    # 2. VIX Airbag Ratio x Cut Heatmap (20 combinations)
    airbag_grid = []
    for pr in (0.98, 1.00, 1.02, 1.05, 1.08):
        for cut in (0.25, 0.50, 0.75, 1.00):
            w = strategy_haa_generalized(
                panel, radar, rebalance_every=21, top_n=3,
                stagger_days=5, use_vix_radar=True, vix_panic_ratio=pr, vix_panic_cut=cut,
            )
            airbag_grid.append({"panic_ratio": pr, "panic_cut": cut, **_eval(f"pr{pr:.2f}_c{cut:.2f}", w)})

    # 3. Rebalance Start-Day Offset Audit (proves no lucky calendar day; staggered vs unstaggered)
    offset_grid = []
    for stag in (1, 5):
        for off in (0, 4, 8, 12, 16):
            w = strategy_haa_generalized(
                panel, radar, rebalance_every=21, top_n=3,
                start_offset=off, stagger_days=stag, use_vix_radar=True,
                vix_panic_ratio=1.02, vix_panic_cut=0.50,
            )
            offset_grid.append({"stagger_days": stag, "start_offset": off, **_eval(f"s{stag}_off{off}", w)})

    # 4. Canary Robustness Check (TIP vs BND vs Dual)
    canary_grid = []
    for label, syms, mode in [
        ("TIP_only", ("TIP",), "all"),
        ("BND_only", ("BND",), "all"),
        ("IEF_only", ("IEF",), "all"),
        ("Dual_TIP_AND_BND", ("TIP", "BND"), "all"),
        ("Dual_TIP_OR_BND", ("TIP", "BND"), "any"),
    ]:
        w = strategy_haa_generalized(
            panel, radar, canary_symbols=syms, canary_mode=mode,
            rebalance_every=21, top_n=3, stagger_days=5,
            use_vix_radar=True, vix_panic_ratio=1.02, vix_panic_cut=0.50,
        )
        canary_grid.append({"canary": label, **_eval(label, w)})

    all_combos = cadence_grid + airbag_grid
    beat_sharpe_full = sum(1 for r in all_combos if r["full_sharpe"] > spy_full_sharpe)
    beat_dd_full = sum(1 for r in all_combos if abs(r["full_max_dd"]) < 0.70 * abs(spy_full_dd))
    beat_sharpe_oos = sum(1 for r in all_combos if r["oos_sharpe"] > spy_oos_sharpe)
    beat_dd_oos = sum(1 for r in all_combos if abs(r["oos_max_dd"]) < 0.75 * abs(spy_oos_dd))

    return {
        "benchmark_spy": {
            "full_cagr": spy_bt.metrics["full"]["cagr"],
            "full_max_dd": spy_full_dd,
            "full_sharpe": spy_full_sharpe,
            "oos_cagr": spy_bt.metrics["out_of_sample"]["cagr"],
            "oos_max_dd": spy_oos_dd,
            "oos_sharpe": spy_oos_sharpe,
        },
        "summary_36_grid": {
            "total_combos": len(all_combos),
            "pct_beat_spy_sharpe_full": beat_sharpe_full / len(all_combos),
            "pct_cut_spy_dd_by_30pct_full": beat_dd_full / len(all_combos),
            "pct_beat_spy_sharpe_oos": beat_sharpe_oos / len(all_combos),
            "pct_cut_spy_dd_by_25pct_oos": beat_dd_oos / len(all_combos),
            "min_full_cagr": min(r["full_cagr"] for r in all_combos),
            "median_full_cagr": float(np.median([r["full_cagr"] for r in all_combos])),
            "max_full_cagr": max(r["full_cagr"] for r in all_combos),
            "worst_full_max_dd": min(r["full_max_dd"] for r in all_combos),
            "median_full_max_dd": float(np.median([r["full_max_dd"] for r in all_combos])),
            "min_full_sharpe": min(r["full_sharpe"] for r in all_combos),
            "median_full_sharpe": float(np.median([r["full_sharpe"] for r in all_combos])),
            "min_oos_cagr": min(r["oos_cagr"] for r in all_combos),
            "median_oos_cagr": float(np.median([r["oos_cagr"] for r in all_combos])),
            "min_oos_sharpe": min(r["oos_sharpe"] for r in all_combos),
            "median_oos_sharpe": float(np.median([r["oos_sharpe"] for r in all_combos])),
        },
        "cadence_x_topn_grid": cadence_grid,
        "airbag_ratio_x_cut_grid": airbag_grid,
        "offset_stagger_audit": offset_grid,
        "canary_robustness": canary_grid,
    }


def run_all_weather_blend_study(
    panel: SpotMarketPanel,
    radar: VolatilityRadarPanel,
) -> dict:
    """Test VIX-Guarded Pension Rebalancer + All-Weather Core Blends (MOC + Hybrid Harsh Friction)."""
    bil_idx = panel.idx("BIL")
    w_spy = strategy_buy_and_hold(panel, "SPY")
    w_core = strategy_haa_with_vix_and_overnight(
        panel, radar, use_vix_radar=True, vix_panic_cut=0.50, stagger_days=5
    )
    w_pen_raw, _ = strategy_vix_guarded_pension(
        panel, radar, vix_ratio_veto=99.0, vix_level_veto=999.0
    )
    w_pen_eq_veto, st_eq_veto = strategy_vix_guarded_pension(
        panel, radar, vix_ratio_veto=1.02, vix_level_veto=32.0, veto_bonds_too=False
    )
    w_pen_all_veto, st_all_veto = strategy_vix_guarded_pension(
        panel, radar, vix_ratio_veto=1.02, vix_level_veto=32.0, veto_bonds_too=True
    )

    # Standard MOC close backtests (10 bps and 25 bps stress)
    moc_10bps = {}
    moc_25bps = {}
    candidates = [
        ("bench_spy", w_spy),
        ("core_haa_bil_vix", w_core),
        ("pension_raw_moc", w_pen_raw),
        ("pension_vix_eq_veto_moc", w_pen_eq_veto),
        ("pension_vix_all_veto_moc", w_pen_all_veto),
        ("blend_80core_20pension", 0.80 * w_core + 0.20 * w_pen_eq_veto),
        ("blend_70core_30pension", 0.70 * w_core + 0.30 * w_pen_eq_veto),
        ("blend_60core_40pension", 0.60 * w_core + 0.40 * w_pen_eq_veto),
        ("blend_50core_50pension", 0.50 * w_core + 0.50 * w_pen_eq_veto),
    ]
    bt_cache: dict[str, BacktestResult] = {}
    for name, w in candidates:
        bt10 = run_simplex_backtest(
            name, panel, w, cost_bps=10.0, cash_col_index=bil_idx,
            eval_start_date="2016-01-01", oos_split_date="2022-01-01",
        )
        bt25 = run_simplex_backtest(
            name, panel, w, cost_bps=25.0, cash_col_index=bil_idx,
            eval_start_date="2016-01-01", oos_split_date="2022-01-01",
        )
        bt_cache[name] = bt10
        moc_10bps[name] = bt10.metrics
        moc_25bps[name] = bt25.metrics

    # Correlation analysis (overall & during SPY worst 5% crash days) on 2016-2026
    mask = np.array([d >= "2016-01-01" for d in panel.dates], dtype=bool)
    r_spy = bt_cache["bench_spy"].daily_returns[mask]
    r_core = bt_cache["core_haa_bil_vix"].daily_returns[mask]
    r_pen = bt_cache["pension_vix_eq_veto_moc"].daily_returns[mask]
    crash_mask = r_spy <= float(np.quantile(r_spy, 0.05))
    oos_mask = np.array([d >= "2022-01-01" for d in panel.dates], dtype=bool)
    correlations = {
        "full_corr_core_vs_pension": float(np.corrcoef(r_core, r_pen)[0, 1]),
        "crash_5pct_corr_core_vs_pension": float(np.corrcoef(r_core[crash_mask], r_pen[crash_mask])[0, 1]),
        "oos_corr_core_vs_pension": float(
            np.corrcoef(
                bt_cache["core_haa_bil_vix"].daily_returns[oos_mask],
                bt_cache["pension_vix_eq_veto_moc"].daily_returns[oos_mask],
            )[0, 1]
        ),
        "full_corr_spy_vs_pension": float(np.corrcoef(r_spy, r_pen)[0, 1]),
        "crash_5pct_corr_spy_vs_pension": float(np.corrcoef(r_spy[crash_mask], r_pen[crash_mask])[0, 1]),
    }

    # Hybrid Realistic Friction (2019-2026 slice -> eval 2020-2026):
    # Core pays harsh next_open overnight gaps + panic slippage (up to 40.5 bps).
    # Pension pays MOC closing-bell execution + panic slippage (strictly requiring MOC order).
    p19, r19 = slice_panel_from_date(panel, "2019-01-01", radar)
    bil19 = p19.idx("BIL")
    w_core19 = strategy_haa_with_vix_and_overnight(p19, r19, use_vix_radar=True, vix_panic_cut=0.50, stagger_days=5)
    w_pen19, _ = strategy_vix_guarded_pension(p19, r19, vix_ratio_veto=1.02, vix_level_veto=32.0, veto_bonds_too=False)
    w_spy19 = strategy_buy_and_hold(p19, "SPY")

    harsh_open = FrictionConfig(base_fee_bps=10.0, base_spread_bps=4.0, panic_slippage_mult=3.5, max_panic_multiplier=8.0, execution_mode="next_open")
    harsh_moc = FrictionConfig(base_fee_bps=10.0, base_spread_bps=4.0, panic_slippage_mult=3.5, max_panic_multiplier=8.0, execution_mode="close")

    bt_spy_h = run_realistic_spot_backtest("spy_harsh", p19, w_spy19, friction=harsh_open, cash_col_index=bil19, eval_start_index=252)
    bt_core_h = run_realistic_spot_backtest("core_next_open_panic", p19, w_core19, friction=harsh_open, cash_col_index=bil19, eval_start_index=252)
    bt_pen_h = run_realistic_spot_backtest("pension_moc_panic", p19, w_pen19, friction=harsh_moc, cash_col_index=bil19, eval_start_index=252)

    # Separate sleeve realistic blend (70% Core next-open + 30% Pension MOC)
    hybrid_real = {
        "spy_harsh_2020_2026": bt_spy_h.metrics["full"],
        "core_next_open_panic_2020_2026": bt_core_h.metrics["full"],
        "pension_moc_panic_2020_2026": bt_pen_h.metrics["full"],
    }
    for w_c, w_p, label in [
        (0.80, 0.20, "hybrid_80core_open_20pen_moc"),
        (0.70, 0.30, "hybrid_70core_open_30pen_moc"),
        (0.60, 0.40, "hybrid_60core_open_40pen_moc"),
    ]:
        blended_r = w_c * bt_core_h.daily_returns + w_p * bt_pen_h.daily_returns
        blended_to = w_c * bt_core_h.turnover + w_p * bt_pen_h.turnover
        blended_cw = w_c * bt_core_h.cash_weight + w_p * bt_pen_h.cash_weight
        hybrid_real[label] = compute_metrics(
            p19.dates, blended_r, blended_to, blended_cw,
            trading_days_per_year=252, start_date=p19.dates[252],
        )

    return {
        "pension_veto_stats": {"eq_veto": st_eq_veto, "all_veto": st_all_veto},
        "correlations": correlations,
        "moc_10bps": moc_10bps,
        "moc_25bps_stress": moc_25bps,
        "hybrid_realistic_2020_2026": hybrid_real,
    }


def run_india_nse_validation(
    panel: SpotMarketPanel,
    radar: IndiaMacroRadarPanel,
) -> dict:
    """Validate Crash-Shield Momentum on fresh Indian NSE Spot ETFs (20 bps delivery+STT & 35 bps stress)."""
    cash_idx = panel.idx("LIQUIDBEES.NS")
    w_nifty = strategy_buy_and_hold(panel, "NIFTYBEES.NS")
    w_gold = strategy_buy_and_hold(panel, "GOLDBEES.NS")
    w_cash = strategy_buy_and_hold(panel, "LIQUIDBEES.NS")
    w_eq_dom = np.zeros((panel.n_days, panel.n_assets), dtype=float)
    for sym in INDIA_DOMESTIC_OFFENSIVE:
        w_eq_dom[:, panel.idx(sym)] = 1.0 / len(INDIA_DOMESTIC_OFFENSIVE)

    # Pure Domestic NSE ETF strategies (zero US equities)
    w_dom_pure_trend = strategy_india_crash_shield(
        panel, radar, offensive_symbols=INDIA_DOMESTIC_OFFENSIVE,
        canary_mode="none", use_india_vix_airbag=False,
    )
    w_dom_india_stress = strategy_india_crash_shield(
        panel, radar, offensive_symbols=INDIA_DOMESTIC_OFFENSIVE,
        canary_mode="india_stress", use_india_vix_airbag=True,
    )
    w_dom_global_tip = strategy_india_crash_shield(
        panel, radar, offensive_symbols=INDIA_DOMESTIC_OFFENSIVE,
        canary_mode="global_tip", use_india_vix_airbag=True,
    )
    w_dom_dual = strategy_india_crash_shield(
        panel, radar, offensive_symbols=INDIA_DOMESTIC_OFFENSIVE,
        canary_mode="dual_india_tip", use_india_vix_airbag=True,
    )

    # NSE + INR-listed Nasdaq (MON100.NS) strategies (still 100% NSE Rupee brokerage)
    w_glb_india_stress = strategy_india_crash_shield(
        panel, radar, offensive_symbols=INDIA_GLOBAL_ON_NSE_OFFENSIVE,
        canary_mode="india_stress", use_india_vix_airbag=True,
    )
    w_glb_global_tip = strategy_india_crash_shield(
        panel, radar, offensive_symbols=INDIA_GLOBAL_ON_NSE_OFFENSIVE,
        canary_mode="global_tip", use_india_vix_airbag=True,
    )

    strats_20bps = {}
    strats_35bps = {}
    all_strats = [
        ("bench_nifty50_bees", w_nifty),
        ("bench_gold_bees", w_gold),
        ("bench_liquid_bees", w_cash),
        ("bench_equal_domestic_8", w_eq_dom),
        ("dom_pure_trend_cash_shield", w_dom_pure_trend),
        ("dom_india_vix_fx_shield", w_dom_india_stress),
        ("dom_lagged_us_tip_vix_shield", w_dom_global_tip),
        ("dom_dual_canary_vix_shield", w_dom_dual),
        ("nse_plus_mon100_india_shield", w_glb_india_stress),
        ("nse_plus_mon100_tip_shield", w_glb_global_tip),
    ]
    for name, w in all_strats:
        bt20 = run_simplex_backtest(
            name, panel, w, cost_bps=20.0, cash_col_index=cash_idx,
            trading_days_per_year=252, eval_start_date="2016-01-01", oos_split_date="2022-01-01",
        )
        bt35 = run_simplex_backtest(
            name, panel, w, cost_bps=35.0, cash_col_index=cash_idx,
            trading_days_per_year=252, eval_start_date="2016-01-01", oos_split_date="2022-01-01",
        )
        strats_20bps[name] = bt20.metrics
        strats_35bps[name] = bt35.metrics

    # Harsh Volatility-Linked Panic Slippage at realistic iNAV/close execution (20 bps delivery+STT
    # + 6 bps spread blowing out up to 8x = 68 bps during crashes). Note: we intentionally do NOT
    # use Yahoo 9:15 AM IST opening prints for NSE ETFs because thin opening freak-trades (+/-15%
    # away from iNAV) distort open-to-close returns; real NSE ETF orders use limit orders near iNAV.
    harsh_india = FrictionConfig(
        base_fee_bps=20.0, base_spread_bps=6.0, panic_slippage_mult=3.5,
        max_panic_multiplier=8.0, execution_mode="close",
    )
    start_idx = next(i for i, d in enumerate(panel.dates) if d >= "2016-01-01")
    harsh_results = {}
    for name, w in [
        ("bench_nifty50_bees", w_nifty),
        ("dom_pure_trend_cash_shield", w_dom_pure_trend),
        ("dom_india_vix_fx_shield", w_dom_india_stress),
        ("dom_lagged_us_tip_vix_shield", w_dom_global_tip),
        ("nse_plus_mon100_tip_shield", w_glb_global_tip),
    ]:
        bt_h = run_realistic_spot_backtest(
            name, panel, w, friction=harsh_india, cash_col_index=cash_idx,
            trading_days_per_year=252, eval_start_index=start_idx,
        )
        harsh_results[name] = bt_h.metrics["full"]

    # Parameter stability check on Pure Domestic India Cash-Shield (12 combos: 4 cadences x 3 top_n)
    nifty_full_sharpe = strats_20bps["bench_nifty50_bees"]["full"]["sharpe"]
    nifty_full_dd = strats_20bps["bench_nifty50_bees"]["full"]["max_drawdown"]
    nifty_oos_sharpe = strats_20bps["bench_nifty50_bees"]["out_of_sample"]["sharpe"]
    india_grid = []
    for reb in (15, 21, 30, 42):
        for top_n in (2, 3, 4):
            w = strategy_india_crash_shield(
                panel, radar, offensive_symbols=INDIA_DOMESTIC_OFFENSIVE,
                safe_symbols=("LIQUIDBEES.NS",),
                canary_mode="none", use_india_vix_airbag=False,
                rebalance_every=reb, top_n=top_n, stagger_days=5,
            )
            bt = run_simplex_backtest(
                f"in_reb{reb}_n{top_n}", panel, w, cost_bps=20.0, cash_col_index=cash_idx,
                trading_days_per_year=252, eval_start_date="2016-01-01", oos_split_date="2022-01-01",
            )
            f, o = bt.metrics["full"], bt.metrics["out_of_sample"]
            india_grid.append({
                "rebalance_every": reb,
                "top_n": top_n,
                "full_cagr": f["cagr"],
                "full_max_dd": f["max_drawdown"],
                "full_sharpe": f["sharpe"],
                "oos_cagr": o["cagr"],
                "oos_max_dd": o["max_drawdown"],
                "oos_sharpe": o["sharpe"],
            })

    return {
        "date_range": [panel.dates[0], panel.dates[-1]],
        "n_days": panel.n_days,
        "delivery_20bps": strats_20bps,
        "stress_35bps": strats_35bps,
        "harsh_panic_slippage_2016_2026": harsh_results,
        "domestic_stability_12_grid": {
            "pct_beat_nifty_sharpe_full": sum(1 for r in india_grid if r["full_sharpe"] > nifty_full_sharpe) / len(india_grid),
            "pct_beat_nifty_sharpe_oos": sum(1 for r in india_grid if r["oos_sharpe"] > nifty_oos_sharpe) / len(india_grid),
            "pct_cut_nifty_dd_by_30pct_full": sum(1 for r in india_grid if abs(r["full_max_dd"]) < 0.70 * abs(nifty_full_dd)) / len(india_grid),
            "min_full_cagr": min(r["full_cagr"] for r in india_grid),
            "median_full_cagr": float(np.median([r["full_cagr"] for r in india_grid])),
            "max_full_cagr": max(r["full_cagr"] for r in india_grid),
            "worst_full_max_dd": min(r["full_max_dd"] for r in india_grid),
            "median_full_max_dd": float(np.median([r["full_max_dd"] for r in india_grid])),
            "min_oos_cagr": min(r["oos_cagr"] for r in india_grid),
            "median_oos_cagr": float(np.median([r["oos_cagr"] for r in india_grid])),
            "rows": india_grid,
        },
    }
