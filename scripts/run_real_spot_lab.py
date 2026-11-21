"""Real-market spot-only wealth & crash-survival lab (US ETFs + Binance Spot Crypto).

Downloads/caches free multi-year daily spot data, runs head-to-head out-of-sample
backtests with realistic l1 turnover fees and zero lookahead, and outputs clean
JSON + summary tables covering full period, in-sample, and untouched out-of-sample
(2022–2026) crash survival.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from mfsm_sim.real_backtest import run_simplex_backtest
from mfsm_sim.real_data import (
    DEFAULT_CRYPTO_SPOT_UNIVERSE,
    DEFAULT_ETF_UNIVERSE,
    load_binance_spot_panel,
    load_yahoo_etf_panel,
)
from mfsm_sim.real_strategies import (
    blend_strategies,
    strategy_60_40,
    strategy_buy_and_hold,
    strategy_dual_momentum_gtaa,
    strategy_haa_canary_momentum,
    strategy_panic_dip_bouncer,
)


def run_etf_lab(cost_bps: float = 10.0) -> dict:
    panel = load_yahoo_etf_panel(DEFAULT_ETF_UNIVERSE)
    cash_idx = panel.idx("SHY")
    risk_syms = ("SPY", "QQQ", "IWM", "XLK", "XLF", "XLE", "XLV", "XLI", "EFA", "EEM", "GLD")

    w_spy = strategy_buy_and_hold(panel, "SPY")
    w_6040 = strategy_60_40(panel, "SPY", "IEF")
    w_cash = strategy_buy_and_hold(panel, "SHY")

    w_haa = strategy_haa_canary_momentum(panel, top_n=3, stagger_days=5, pca_stress_cut=0.0)
    w_haa_pca = strategy_haa_canary_momentum(panel, top_n=3, stagger_days=5, pca_stress_cut=0.40)
    w_gtaa = strategy_dual_momentum_gtaa(
        panel, risk_symbols=risk_syms, cash_symbol="SHY",
        lookback_days=126, trend_sma_days=200, top_n=3, rebalance_every=5, stagger_days=5,
    )
    w_dip_blind, st_blind = strategy_panic_dip_bouncer(
        panel, risk_symbols=risk_syms, cash_symbol="SHY",
        use_conformal_bouncer=False, trend_filter_only=False,
    )
    w_dip_trend, st_trend = strategy_panic_dip_bouncer(
        panel, risk_symbols=risk_syms, cash_symbol="SHY",
        use_conformal_bouncer=False, trend_filter_only=True,
    )
    w_dip_conf, st_conf = strategy_panic_dip_bouncer(
        panel, risk_symbols=risk_syms, cash_symbol="SHY",
        use_conformal_bouncer=True, use_circuit_breaker=True,
    )
    w_blend = blend_strategies([w_haa, w_gtaa, w_dip_trend], [0.45, 0.35, 0.20])
    w_blend_conf = blend_strategies([w_haa, w_gtaa, w_dip_conf], [0.45, 0.35, 0.20])

    candidates = [
        ("bench_spy_buy_hold", w_spy),
        ("bench_60_40", w_6040),
        ("bench_cash_shy", w_cash),
        ("p1_haa_canary", w_haa),
        ("p1b_haa_plus_pca_stress", w_haa_pca),
        ("p2_weekly_dual_mom_gtaa", w_gtaa),
        ("p3a_panic_dip_blind", w_dip_blind),
        ("p3b_panic_dip_uptrend_only", w_dip_trend),
        ("p3c_panic_dip_conformal", w_dip_conf),
        ("p4a_all_weather_blend", w_blend),
        ("p4b_all_weather_conformal_blend", w_blend_conf),
    ]

    results = {}
    for name, w in candidates:
        bt = run_simplex_backtest(
            name, panel, w, cost_bps=cost_bps, cash_col_index=cash_idx,
            trading_days_per_year=252, eval_start_date="2016-01-01", oos_split_date="2022-01-01",
        )
        results[name] = bt.metrics

    return {
        "arena": "real_us_spot_etfs",
        "date_range": [panel.dates[0], panel.dates[-1]],
        "symbols": list(panel.symbols),
        "cost_bps": cost_bps,
        "dip_bouncer_stats": {
            "blind": st_blind,
            "uptrend_only": st_trend,
            "conformal": st_conf,
        },
        "strategies": results,
    }


def run_crypto_spot_lab(cost_bps: float = 15.0) -> dict:
    panel = load_binance_spot_panel(DEFAULT_CRYPTO_SPOT_UNIVERSE)
    risk_syms = panel.symbols

    # Benchmarks: BTC buy & hold + equal-weight basket (with explicit USDT cash column)
    import numpy as np
    w_btc = np.zeros((panel.n_days, panel.n_assets + 1), dtype=float)
    w_btc[:, panel.idx("BTCUSDT")] = 1.0
    w_eq = np.zeros((panel.n_days, panel.n_assets + 1), dtype=float)
    w_eq[:, : panel.n_assets] = 1.0 / panel.n_assets

    w_trend_90 = strategy_dual_momentum_gtaa(
        panel, risk_symbols=risk_syms, cash_symbol=None,
        lookback_days=60, trend_sma_days=100, vol_lookback=30,
        top_n=3, rebalance_every=3, stagger_days=3,
        use_vol_adjusted_rank=True, trading_days_per_year=365,
    )
    w_trend_vol = strategy_dual_momentum_gtaa(
        panel, risk_symbols=risk_syms, cash_symbol=None,
        lookback_days=60, trend_sma_days=100, vol_lookback=30,
        top_n=3, rebalance_every=3, stagger_days=3,
        use_vol_adjusted_rank=True, vol_target_annual=0.35, trading_days_per_year=365,
    )
    w_dip_blind, st_blind = strategy_panic_dip_bouncer(
        panel, risk_symbols=risk_syms, cash_symbol=None,
        use_conformal_bouncer=False, trend_filter_only=False,
        z_thresh=-2.2, min_drop=-0.08, hold_days=7, max_slots=3,
    )
    w_dip_conf, st_conf = strategy_panic_dip_bouncer(
        panel, risk_symbols=risk_syms, cash_symbol=None,
        use_conformal_bouncer=True, use_circuit_breaker=True,
        z_thresh=-2.2, min_drop=-0.08, hold_days=7, max_slots=3,
        min_train_events=60,
    )
    w_blend = blend_strategies([w_trend_vol, w_dip_conf], [0.75, 0.25])

    candidates = [
        ("bench_btc_spot_hold", w_btc),
        ("bench_equal_crypto_basket", w_eq),
        ("c1_spot_trend_cash_shield", w_trend_90),
        ("c2_spot_trend_vol_capped_cash", w_trend_vol),
        ("c3a_crypto_panic_dip_blind", w_dip_blind),
        ("c3b_crypto_panic_dip_conformal", w_dip_conf),
        ("c4_crypto_trend_plus_dip_blend", w_blend),
    ]

    results = {}
    for name, w in candidates:
        bt = run_simplex_backtest(
            name, panel, w, cost_bps=cost_bps, cash_col_index=None,
            trading_days_per_year=365, eval_start_date="2021-06-01", oos_split_date="2024-01-01",
        )
        results[name] = bt.metrics

    return {
        "arena": "real_binance_spot_crypto",
        "date_range": [panel.dates[0], panel.dates[-1]],
        "symbols": list(panel.symbols),
        "cost_bps": cost_bps,
        "dip_bouncer_stats": {"blind": st_blind, "conformal": st_conf},
        "strategies": results,
    }


def _print_table(title: str, strategies: dict, slice_key: str) -> None:
    print(f"\n=== {title} [{slice_key}] ===")
    print(f"{'Strategy':33s} {'CAGR':>7s} {'MaxDD':>8s} {'Sharpe':>7s} {'Calmar':>7s} {'Cash%':>6s} {'Turn/y':>7s} {'WorstYr':>12s}")
    for name, slices in strategies.items():
        m = slices[slice_key]
        if m.get("days", 0) < 2:
            continue
        cal = f"{m['calmar']:.2f}" if m.get("calmar") is not None else "  n/a"
        wy = m.get("worst_calendar_year")
        wy_s = f"{wy['year']}:{wy['return']*100:+.1f}%" if wy else "n/a"
        print(
            f"{name:33s} {m['cagr']*100:+6.1f}% {m['max_drawdown']*100:+7.1f}% "
            f"{m['sharpe']:7.2f} {cal:>7s} {m['avg_cash_weight']*100:5.1f}% "
            f"{m['ann_turnover']:7.2f} {wy_s:>12s}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arena", choices=("etf", "crypto", "both"), default="both")
    parser.add_argument("--output", type=Path, help="fresh JSON output path")
    args = parser.parse_args()

    out = {}
    if args.arena in ("etf", "both"):
        etf = run_etf_lab()
        out["etf"] = etf
        _print_table("REAL US SPOT ETFs (2016–Nov 2026)", etf["strategies"], "full")
        _print_table("REAL US SPOT ETFs — UNSEEN OOS (2022–Nov 2026)", etf["strategies"], "out_of_sample")
    if args.arena in ("crypto", "both"):
        cr = run_crypto_spot_lab()
        out["crypto"] = cr
        _print_table("REAL BINANCE SPOT CRYPTO (2021–Nov 2026)", cr["strategies"], "full")
        _print_table("REAL BINANCE SPOT CRYPTO — UNSEEN OOS (2024–Nov 2026)", cr["strategies"], "out_of_sample")

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
