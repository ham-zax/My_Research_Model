"""Run the 4-part Structural Plumbing Alpha Lab on REAL 2016–Nov 2026 spot markets."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import numpy as np

from mfsm_sim.real_backtest import run_simplex_backtest
from mfsm_sim.real_data import DEFAULT_CRYPTO_SPOT_UNIVERSE, load_binance_spot_panel
from mfsm_sim.real_strategies import strategy_buy_and_hold, strategy_dual_momentum_gtaa
from mfsm_sim.structural_alpha import (
    analyze_crypto_continent_clock,
    decompose_overnight_intraday,
    strategy_crypto_funding_radar_trend,
    strategy_haa_with_vix_and_overnight,
    strategy_pension_calendar_rebalance,
    strategy_vix_term_shield,
)
from mfsm_sim.structural_data import (
    CRYPTO_SESSION_SYMBOLS,
    load_crypto_session_panel,
    load_daily_funding_radar,
    load_extended_etf_and_vix_radar,
)


def _print_table(title: str, strategies: dict, slice_key: str) -> None:
    print(f"\n=== {title} [{slice_key}] ===")
    print(f"{'Strategy':35s} {'CAGR':>7s} {'MaxDD':>8s} {'Sharpe':>7s} {'Calmar':>7s} {'Cash%':>6s} {'Turn/y':>7s} {'2022/2026':>18s}")
    for name, slices in strategies.items():
        m = slices[slice_key]
        if m.get("days", 0) < 2:
            continue
        cal = f"{m['calmar']:.2f}" if m.get("calmar") is not None else "  n/a"
        ar = m.get("annual_returns", {})
        y22 = f"{ar['2022']*100:+.1f}%" if "2022" in ar else "n/a"
        y26 = f"{ar['2026']*100:+.1f}%" if "2026" in ar else "n/a"
        print(
            f"{name:35s} {m['cagr']*100:+6.1f}% {m['max_drawdown']*100:+7.1f}% "
            f"{m['sharpe']:7.2f} {cal:>7s} {m['avg_cash_weight']*100:5.1f}% "
            f"{m['ann_turnover']:7.2f} {y22:>8s} / {y26:>7s}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="optional JSON output path")
    args = parser.parse_args()

    # 1. US ETFs + VIX/VIX3M Radar + BIL True T-Bills + Pension Calendar + Overnight Decomposition
    panel, radar = load_extended_etf_and_vix_radar()
    bil_idx = panel.idx("BIL")

    # Clock anatomy: Overnight vs Daytime on SPY, QQQ, GLD (2016–2026)
    on_ret, id_ret = decompose_overnight_intraday(panel)
    eval_mask = np.array([d >= "2016-01-01" for d in panel.dates], dtype=bool)
    clock_anatomy = {}
    for sym in ("SPY", "QQQ", "IWM", "GLD", "TLT"):
        j = panel.idx(sym)
        tot = float(np.prod(1.0 + panel.returns()[eval_mask, j]) - 1.0)
        on_c = float(np.prod(1.0 + on_ret[eval_mask, j]) - 1.0)
        id_c = float(np.prod(1.0 + id_ret[eval_mask, j]) - 1.0)
        clock_anatomy[sym] = {"total_2016_2026": tot, "overnight_only": on_c, "daytime_only": id_c}

    w_spy = strategy_buy_and_hold(panel, "SPY")
    w_bil = strategy_buy_and_hold(panel, "BIL")
    w_vix_spy = strategy_vix_term_shield(panel, radar, risk_symbol="SPY", cash_symbol="BIL")
    w_vix_qqq = strategy_vix_term_shield(panel, radar, risk_symbol="QQQ", cash_symbol="BIL")
    w_haa_bil = strategy_haa_with_vix_and_overnight(panel, radar, use_vix_radar=False, use_overnight_rank=False)
    w_haa_vix = strategy_haa_with_vix_and_overnight(panel, radar, use_vix_radar=True, vix_panic_cut=0.50)
    w_haa_on = strategy_haa_with_vix_and_overnight(panel, radar, use_vix_radar=False, use_overnight_rank=True)
    w_pension_m, st_pm = strategy_pension_calendar_rebalance(panel, window_days=4, drift_threshold=0.025, quarter_end_only=False)
    w_pension_q, st_pq = strategy_pension_calendar_rebalance(panel, window_days=5, drift_threshold=0.040, quarter_end_only=True)

    etf_strats = {}
    for name, w, bps in [
        ("bench_spy_hold", w_spy, 10.0),
        ("bench_true_tbills_bil", w_bil, 10.0),
        ("s1_vix_radar_spy", w_vix_spy, 10.0),
        ("s1_vix_radar_qqq", w_vix_qqq, 10.0),
        ("s2_haa_true_tbills_10bps", w_haa_bil, 10.0),
        ("s2_haa_true_tbills_25bps_stress", w_haa_bil, 25.0),
        ("s2b_haa_plus_vix_radar", w_haa_vix, 10.0),
        ("s2c_haa_overnight_tribe_rank", w_haa_on, 10.0),
        ("s3a_pension_month_end_flow", w_pension_m, 10.0),
        ("s3b_pension_quarter_end_flow", w_pension_q, 10.0),
    ]:
        bt = run_simplex_backtest(
            name, panel, w, cost_bps=bps, cash_col_index=bil_idx,
            trading_days_per_year=252, eval_start_date="2016-01-01", oos_split_date="2022-01-01",
        )
        etf_strats[name] = bt.metrics

    # 2. Binance Spot Crypto + Read-Only Perpetual Funding Radar + 3-Continent Session Clock
    c_panel = load_binance_spot_panel(DEFAULT_CRYPTO_SPOT_UNIVERSE)
    funding = load_daily_funding_radar(c_panel.symbols, c_panel.dates)
    sessions = load_crypto_session_panel(CRYPTO_SESSION_SYMBOLS)
    session_report = analyze_crypto_continent_clock(sessions)

    w_btc = np.zeros((c_panel.n_days, c_panel.n_assets + 1))
    w_btc[:, c_panel.idx("BTCUSDT")] = 1.0
    w_c_base, _ = strategy_crypto_funding_radar_trend(c_panel, funding, use_funding_radar=False)
    w_c_fund, st_cf = strategy_crypto_funding_radar_trend(
        c_panel, funding, use_funding_radar=True, euphoria_annual_funding=0.40, negative_funding_boost=True
    )
    w_c_fund_strict, st_cfs = strategy_crypto_funding_radar_trend(
        c_panel, funding, use_funding_radar=True, euphoria_annual_funding=0.30, negative_funding_boost=False
    )

    crypto_strats = {}
    for name, w, bps in [
        ("bench_btc_spot_hold", w_btc, 15.0),
        ("c_base_vol_trend_15bps", w_c_base, 15.0),
        ("c_base_vol_trend_35bps_stress", w_c_base, 35.0),
        ("c_plus_funding_radar_euphoria", w_c_fund, 15.0),
        ("c_plus_funding_strict_trim", w_c_fund_strict, 15.0),
    ]:
        bt = run_simplex_backtest(
            name, c_panel, w, cost_bps=bps, cash_col_index=None,
            trading_days_per_year=365, eval_start_date="2021-06-01", oos_split_date="2024-01-01",
        )
        crypto_strats[name] = bt.metrics

    print("\n=== TWO-TRIBES CLOCK ANATOMY: US ETFs (2016–Nov 2026) ===")
    for sym, v in clock_anatomy.items():
        print(f"  {sym:5s}  Total={v['total_2016_2026']*100:+7.1f}%  |  Overnight={v['overnight_only']*100:+7.1f}%  |  Daytime={v['daytime_only']*100:+7.1f}%")

    _print_table("STRUCTURAL PLUMBING LAB — US SPOT ETFs (2016–Nov 2026)", etf_strats, "full")
    _print_table("STRUCTURAL PLUMBING LAB — US SPOT ETFs OOS (2022–Nov 2026)", etf_strats, "out_of_sample")
    print("Pension window stats: month_end=", st_pm, "quarter_end=", st_pq)

    _print_table("STRUCTURAL PLUMBING LAB — CRYPTO SPOT + FUNDING RADAR (2021–Nov 2026)", crypto_strats, "full")
    _print_table("STRUCTURAL PLUMBING LAB — CRYPTO SPOT OOS (2024–Nov 2026)", crypto_strats, "out_of_sample")
    print("Crypto funding radar stats: default=", st_cf, "strict=", st_cfs)

    print("\n=== 3-CONTINENT CLOCK ANATOMY: BINANCE SPOT CRYPTO (2022–Nov 2026) ===")
    for sym, v in session_report["per_coin"].items():
        fs = v["full_session_compound"]
        os_ = v["oos_2024_2026_session_compound"]
        print(
            f"  {sym:8s} HODL={v['full_hodl_return']*100:+6.1f}% | "
            f"Full(Asia={fs['asia']*100:+6.1f}%, EU={fs['europe']*100:+6.1f}%, US={fs['us']*100:+6.1f}%) | "
            f"2024-26(Asia={os_['asia']*100:+6.1f}%, EU={os_['europe']*100:+6.1f}%, US={os_['us']*100:+6.1f}%) | "
            f"US-AccumSpot OOS={v['us_accumulation_spot_oos_ret']*100:+6.1f}% (DD={v['us_accumulation_spot_oos_maxdd']*100:+5.1f}%)"
        )

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        out = {
            "clock_anatomy_us": clock_anatomy,
            "etf_strategies": etf_strats,
            "pension_stats": {"monthly": st_pm, "quarterly": st_pq},
            "crypto_strategies": crypto_strats,
            "crypto_funding_stats": {"default": st_cf, "strict": st_cfs},
            "crypto_sessions": session_report,
        }
        args.output.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
