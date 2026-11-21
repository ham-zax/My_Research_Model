"""Verify 2019–2026 Alternate-History Reality Engine against real 2020/2022/2026 crises
and torture-test our surviving spot strategies under overnight gap risk & panic slippage.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import numpy as np

from mfsm_sim.real_data import DEFAULT_CRYPTO_SPOT_UNIVERSE, load_binance_spot_panel
from mfsm_sim.real_strategies import strategy_buy_and_hold, strategy_dual_momentum_gtaa
from mfsm_sim.reality_engine import (
    FrictionConfig,
    calibrate_reality_model,
    compute_reality_diagnostics,
    generate_alternate_history,
    run_realistic_spot_backtest,
    slice_panel_from_date,
)
from mfsm_sim.structural_alpha import (
    strategy_haa_with_vix_and_overnight,
    strategy_pension_calendar_rebalance,
)
from mfsm_sim.structural_data import load_extended_etf_and_vix_radar


def _summarize_distribution(dicts: list[dict], keys: tuple[str, ...]) -> dict:
    out = {}
    for k in keys:
        vals = np.array([d[k] for d in dicts], dtype=float)
        out[k] = {
            "p10": float(np.quantile(vals, 0.10)),
            "median": float(np.quantile(vals, 0.50)),
            "p90": float(np.quantile(vals, 0.90)),
        }
    return out


def _named_crisis_stats(panel, anchor: str, start: str, end: str) -> dict:
    idx = [i for i, d in enumerate(panel.dates) if start <= d <= end]
    if len(idx) < 5:
        return {"days": len(idx)}
    a_idx = panel.idx(anchor)
    c = panel.close[idx, a_idx]
    r = c[1:] / c[:-1] - 1.0
    peaks = np.maximum.accumulate(c)
    return {
        "days": len(idx),
        "total_return": float(c[-1] / c[0] - 1.0),
        "max_drawdown": float(np.min(c / peaks - 1.0)),
        "worst_1d_drop": float(np.min(r)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--alt-histories", type=int, default=80, help="alternate timelines for fidelity audit")
    parser.add_argument("--stress-paths", type=int, default=40, help="alternate timelines for strategy torture test")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    # 1. Load real cached 2019–Nov 2026 US ETFs + VIX/VIX3M and 2020–Nov 2026 Spot Crypto
    raw_etf, raw_radar = load_extended_etf_and_vix_radar()
    etf_panel, etf_radar = slice_panel_from_date(raw_etf, "2019-01-01", raw_radar)
    crypto_panel = load_binance_spot_panel(DEFAULT_CRYPTO_SPOT_UNIVERSE)

    etf_risk = ("SPY", "QQQ", "IWM", "XLK", "XLF", "XLE", "XLV", "XLI", "EFA", "EEM", "GLD")
    etf_model = calibrate_reality_model(
        etf_panel, anchor_symbol="SPY", radar=etf_radar, trading_days_per_year=252, mean_block_length=15
    )
    crypto_model = calibrate_reality_model(
        crypto_panel, anchor_symbol="BTCUSDT", radar=None, trading_days_per_year=365, mean_block_length=12
    )

    real_etf_diag = compute_reality_diagnostics(etf_panel, "SPY", etf_risk, 252)
    real_crypto_diag = compute_reality_diagnostics(crypto_panel, "BTCUSDT", crypto_panel.symbols, 365)

    named_crises = {
        "us_covid_2020": _named_crisis_stats(etf_panel, "SPY", "2020-02-15", "2020-04-30"),
        "us_bear_2022": _named_crisis_stats(etf_panel, "SPY", "2022-01-01", "2022-12-31"),
        "us_2026_ytd": _named_crisis_stats(etf_panel, "SPY", "2026-01-01", "2026-11-20"),
        "crypto_winter_2022": _named_crisis_stats(crypto_panel, "BTCUSDT", "2022-01-01", "2022-12-31"),
        "crypto_crash_2025_2026": _named_crisis_stats(crypto_panel, "BTCUSDT", "2025-10-01", "2026-11-20"),
    }

    # 2. Generate alternate timelines & verify statistical fidelity against real history
    metric_keys = (
        "ann_vol", "skewness", "excess_kurtosis", "worst_1d_drop", "worst_5d_crash",
        "worst_21d_crash", "max_drawdown", "worst_overnight_gap", "vol_clustering_ac1",
        "calm_cross_asset_corr", "crash_cross_asset_corr",
    )
    alt_etf_diags = []
    for s in range(args.alt_histories):
        ap, _, _ = generate_alternate_history(etf_model, n_days=etf_panel.n_days, seed=1000 + s)
        alt_etf_diags.append(compute_reality_diagnostics(ap, "SPY", etf_risk, 252))

    alt_crypto_diags = []
    for s in range(args.alt_histories):
        ap, _, _ = generate_alternate_history(crypto_model, n_days=crypto_panel.n_days, seed=5000 + s)
        alt_crypto_diags.append(compute_reality_diagnostics(ap, "BTCUSDT", crypto_panel.symbols, 365))

    etf_fidelity = _summarize_distribution(alt_etf_diags, metric_keys)
    crypto_fidelity = _summarize_distribution(alt_crypto_diags, metric_keys)

    # 3. Torture-test surviving strategies under HARSH real friction (next_open gap + panic slippage)
    etf_friction_harsh = FrictionConfig(
        base_fee_bps=10.0, base_spread_bps=4.0, panic_slippage_mult=3.5, execution_mode="next_open"
    )
    etf_friction_close = FrictionConfig(
        base_fee_bps=10.0, base_spread_bps=0.0, panic_slippage_mult=0.0, execution_mode="close"
    )
    crypto_friction_harsh = FrictionConfig(
        base_fee_bps=15.0, base_spread_bps=8.0, panic_slippage_mult=4.0, execution_mode="next_open"
    )

    # Real 2019–2026 friction impact check (exact close vs next_open + panic slippage)
    bil_idx = etf_panel.idx("BIL")
    w_spy_real = strategy_buy_and_hold(etf_panel, "SPY")
    w_haa_real = strategy_haa_with_vix_and_overnight(etf_panel, etf_radar, use_vix_radar=True, vix_panic_cut=0.50)
    w_pen_real, _ = strategy_pension_calendar_rebalance(etf_panel, window_days=4, drift_threshold=0.025)

    real_friction_check = {
        "spy_harsh": run_realistic_spot_backtest(
            "spy_harsh", etf_panel, w_spy_real, friction=etf_friction_harsh, cash_col_index=bil_idx
        ).metrics["full"],
        "haa_vix_ideal_close": run_realistic_spot_backtest(
            "haa_vix_close", etf_panel, w_haa_real, friction=etf_friction_close, cash_col_index=bil_idx
        ).metrics["full"],
        "haa_vix_harsh_gap_slip": run_realistic_spot_backtest(
            "haa_vix_harsh", etf_panel, w_haa_real, friction=etf_friction_harsh, cash_col_index=bil_idx
        ).metrics["full"],
        "pension_harsh_gap_slip": run_realistic_spot_backtest(
            "pension_harsh", etf_panel, w_pen_real, friction=etf_friction_harsh, cash_col_index=bil_idx
        ).metrics["full"],
    }

    # Alternate-History Monte Carlo torture test across 5-year (1260-day) alternate US timelines
    alt_etf_runs: dict[str, list[dict]] = {"spy_hold": [], "haa_vix_harsh": [], "pension_harsh": []}
    for s in range(args.stress_paths):
        ap, ar, _ = generate_alternate_history(etf_model, n_days=1260, seed=9000 + s)
        b_idx = ap.idx("BIL")
        w_s = strategy_buy_and_hold(ap, "SPY")
        w_h = strategy_haa_with_vix_and_overnight(ap, ar, use_vix_radar=True, vix_panic_cut=0.50)
        w_p, _ = strategy_pension_calendar_rebalance(ap, window_days=4, drift_threshold=0.025)
        alt_etf_runs["spy_hold"].append(
            run_realistic_spot_backtest("spy", ap, w_s, friction=etf_friction_harsh, cash_col_index=b_idx).metrics["full"]
        )
        alt_etf_runs["haa_vix_harsh"].append(
            run_realistic_spot_backtest("haa", ap, w_h, friction=etf_friction_harsh, cash_col_index=b_idx).metrics["full"]
        )
        alt_etf_runs["pension_harsh"].append(
            run_realistic_spot_backtest("pen", ap, w_p, friction=etf_friction_harsh, cash_col_index=b_idx).metrics["full"]
        )

    # Alternate-History Monte Carlo torture test across 3-year (1095-day) alternate Crypto timelines
    alt_crypto_runs: dict[str, list[dict]] = {"btc_hold": [], "crypto_vol_trend_harsh": []}
    for s in range(args.stress_paths):
        ap, _, _ = generate_alternate_history(crypto_model, n_days=1095, seed=12000 + s)
        w_b = np.zeros((ap.n_days, ap.n_assets + 1))
        w_b[:, ap.idx("BTCUSDT")] = 1.0
        w_t = strategy_dual_momentum_gtaa(
            ap, risk_symbols=ap.symbols, cash_symbol=None,
            lookback_days=60, trend_sma_days=100, vol_lookback=30,
            top_n=3, rebalance_every=5, stagger_days=3,
            use_vol_adjusted_rank=True, vol_target_annual=0.35, trading_days_per_year=365,
        )
        alt_crypto_runs["btc_hold"].append(
            run_realistic_spot_backtest(
                "btc", ap, w_b, friction=crypto_friction_harsh, trading_days_per_year=365, eval_start_index=120
            ).metrics["full"]
        )
        alt_crypto_runs["crypto_vol_trend_harsh"].append(
            run_realistic_spot_backtest(
                "ctrend", ap, w_t, friction=crypto_friction_harsh, trading_days_per_year=365, eval_start_index=120
            ).metrics["full"]
        )

    def _agg_strat(rows: list[dict]) -> dict:
        cagrs = np.array([r["cagr"] for r in rows])
        dds = np.array([r["max_drawdown"] for r in rows])
        sharpes = np.array([r["sharpe"] for r in rows])
        costs = np.array([r["avg_effective_cost_bps"] for r in rows])
        return {
            "median_cagr": float(np.median(cagrs)),
            "p10_cagr": float(np.quantile(cagrs, 0.10)),
            "median_max_dd": float(np.median(dds)),
            "worst_p10_dd": float(np.quantile(dds, 0.10)),
            "median_sharpe": float(np.median(sharpes)),
            "pct_positive_paths": float(np.mean(cagrs > 0.0)),
            "avg_cost_bps": float(np.mean(costs)),
        }

    alt_etf_summary = {k: _agg_strat(v) for k, v in alt_etf_runs.items()}
    alt_crypto_summary = {k: _agg_strat(v) for k, v in alt_crypto_runs.items()}

    # Print crisp audit tables
    print("\n=== REAL 2019–2026 NAMED CRISIS BENCHMARKS ===")
    for k, v in named_crises.items():
        print(f"  {k:24s} days={v['days']:3d}  ret={v['total_return']*100:+6.1f}%  maxDD={v['max_drawdown']*100:+6.1f}%  worst1d={v['worst_1d_drop']*100:+6.2f}%")

    print(f"\n=== FIDELITY AUDIT: US ETFs 2019–2026 (Real vs {args.alt_histories} Alternate Histories) ===")
    for k in metric_keys:
        r_val = real_etf_diag[k]
        a = etf_fidelity[k]
        in_band = "IN-BAND" if a["p10"] <= r_val <= a["p90"] else "OUTSIDE"
        print(f"  {k:24s} Real={r_val:+8.3f}  |  Alt [p10={a['p10']:+7.3f}, med={a['median']:+7.3f}, p90={a['p90']:+7.3f}]  {in_band}")

    print(f"\n=== FIDELITY AUDIT: SPOT CRYPTO 2020–2026 (Real vs {args.alt_histories} Alternate Histories) ===")
    for k in metric_keys:
        r_val = real_crypto_diag[k]
        a = crypto_fidelity[k]
        in_band = "IN-BAND" if a["p10"] <= r_val <= a["p90"] else "OUTSIDE"
        print(f"  {k:24s} Real={r_val:+8.3f}  |  Alt [p10={a['p10']:+7.3f}, med={a['median']:+7.3f}, p90={a['p90']:+7.3f}]  {in_band}")

    print("\n=== REAL 2020–2026 FRICTION IMPACT (Close vs Next-Open Gap + Panic Slippage) ===")
    for k, m in real_friction_check.items():
        print(
            f"  {k:24s} CAGR={m['cagr']*100:+6.1f}%  MaxDD={m['max_drawdown']*100:+6.1f}%  "
            f"Sharpe={m['sharpe']:5.2f}  avgCost={m['avg_effective_cost_bps']:4.1f}bps (max {m['max_effective_cost_bps']:4.1f}bps)"
        )

    print(f"\n=== ALTERNATE-HISTORY TORTURE TEST: US ETFs ({args.stress_paths}x 5-Year Paths, Harsh Gap + Panic Slippage) ===")
    for k, m in alt_etf_summary.items():
        print(
            f"  {k:24s} medCAGR={m['median_cagr']*100:+6.1f}% (p10={m['p10_cagr']*100:+5.1f}%)  "
            f"medDD={m['median_max_dd']*100:+6.1f}% (p10={m['worst_p10_dd']*100:+6.1f}%)  "
            f"medSharpe={m['median_sharpe']:4.2f}  pos%={m['pct_positive_paths']*100:5.1f}%"
        )

    print(f"\n=== ALTERNATE-HISTORY TORTURE TEST: SPOT CRYPTO ({args.stress_paths}x 3-Year Paths, Harsh Gap + Panic Slippage) ===")
    for k, m in alt_crypto_summary.items():
        print(
            f"  {k:24s} medCAGR={m['median_cagr']*100:+6.1f}% (p10={m['p10_cagr']*100:+5.1f}%)  "
            f"medDD={m['median_max_dd']*100:+6.1f}% (p10={m['worst_p10_dd']*100:+6.1f}%)  "
            f"medSharpe={m['median_sharpe']:4.2f}  pos%={m['pct_positive_paths']*100:5.1f}%"
        )

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "named_crises": named_crises,
            "real_etf_diag": real_etf_diag,
            "etf_fidelity": etf_fidelity,
            "real_crypto_diag": real_crypto_diag,
            "crypto_fidelity": crypto_fidelity,
            "real_friction_check": real_friction_check,
            "alt_etf_summary": alt_etf_summary,
            "alt_crypto_summary": alt_crypto_summary,
        }
        args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
