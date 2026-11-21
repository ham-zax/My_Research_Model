"""Run Milestone #2: Slow-In / Fast-Exit Crypto Cycle + Euphoria Exit & Copula Pair-Rotator."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from mfsm_sim.crypto_cycle_and_pairs import (
    load_us_twins_panel,
    run_part_a_crypto_cycle_study,
    run_part_b_copula_twins_study,
)
from mfsm_sim.real_data import DEFAULT_CRYPTO_SPOT_UNIVERSE, load_binance_spot_panel
from mfsm_sim.structural_data import load_daily_funding_radar


def _print_table(title: str, strats: dict, slice_key: str) -> None:
    print(f"\n=== {title} [{slice_key}] ===")
    print(f"{'Strategy':36s} {'CAGR':>7s} {'MaxDD':>8s} {'Sharpe':>7s} {'Calmar':>7s} {'Cash%':>6s} {'Turn/y':>7s} {'2022/2025/2026':>24s}")
    for name, slices in strats.items():
        m = slices[slice_key] if slice_key in slices else slices
        cal = f"{m['calmar']:.2f}" if m.get("calmar") is not None else "  n/a"
        ar = m.get("annual_returns", {})
        y22 = f"{ar['2022']*100:+.1f}%" if "2022" in ar else "n/a"
        y25 = f"{ar['2025']*100:+.1f}%" if "2025" in ar else "n/a"
        y26 = f"{ar['2026']*100:+.1f}%" if "2026" in ar else "n/a"
        print(
            f"{name:36s} {m['cagr']*100:+6.1f}% {m['max_drawdown']*100:+7.1f}% "
            f"{m['sharpe']:7.2f} {cal:>7s} {m['avg_cash_weight']*100:5.1f}% "
            f"{m['ann_turnover']:7.2f} {y22:>7s}/{y25:>7s}/{y26:>7s}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--alt-paths", type=int, default=40)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/derived/milestone2_crypto_pairs/result.json"),
    )
    args = parser.parse_args()

    c_panel = load_binance_spot_panel(DEFAULT_CRYPTO_SPOT_UNIVERSE)
    funding = load_daily_funding_radar(c_panel.symbols, c_panel.dates)
    us_panel = load_us_twins_panel()

    part_a = run_part_a_crypto_cycle_study(c_panel, funding, n_alt_paths=args.alt_paths)
    print("\n================ PART A: SLOW-IN / FAST-EXIT CRYPTO CYCLE + EUPHORIA EXIT ================")
    print("21d + Euphoria stats:", part_a["stats"]["21d_euph"])
    _print_table("CRYPTO CYCLE ENGINE (15 bps)", part_a["crypto_15bps"], "full")
    _print_table("CRYPTO CYCLE ENGINE (15 bps)", part_a["crypto_15bps"], "out_of_sample")
    _print_table("CRYPTO CYCLE ENGINE (35 bps STRESS)", part_a["crypto_35bps_stress"], "full")
    _print_table("CRYPTO CYCLE ENGINE (35 bps STRESS)", part_a["crypto_35bps_stress"], "out_of_sample")
    _print_table("CRYPTO HARSH PANIC SLIPPAGE (REAL 2021-2026)", part_a["real_harsh_panic_slippage"], "full")

    g = part_a["stability_18_grid"]
    print("\n=== CRYPTO 18-COMBO PARAMETER STABILITY GRID (14/21/30d x EXIT 0.96/0.98/1.00 x EUPHORIA OFF/ON) ===")
    print(
        f"Beat BTC Sharpe: Full={g['pct_beat_btc_sharpe_full']*100:.0f}% | OOS={g['pct_beat_btc_sharpe_oos']*100:.0f}% | "
        f"Cut BTC MaxDD >50% Full={g['pct_cut_btc_dd_in_half_full']*100:.0f}%"
    )
    print(
        f"Full CAGR [{g['min_full_cagr']*100:+.1f}%, med {g['median_full_cagr']*100:+.1f}%, max {g['max_full_cagr']*100:+.1f}%] | "
        f"OOS CAGR [{g['min_oos_cagr']*100:+.1f}%, med {g['median_oos_cagr']*100:+.1f}%, max {g['max_oos_cagr']*100:+.1f}%]"
    )
    print(
        f"Full MaxDD worst={g['worst_full_max_dd']*100:+.1f}% (med {g['median_full_max_dd']*100:+.1f}%) | "
        f"Turnover med={g['median_turnover']:.1f}x (max {g['max_turnover']:.1f}x)"
    )

    print("\n=== TIMING-LUCK AUDIT: 1-TRANCHE vs 3-TRANCHE STAGGERED (7 START-DAY OFFSETS, 15 BPS) ===")
    for label, rows in part_a["timing_luck_audit"].items():
        fc = [r["full_cagr"] for r in rows]
        oc = [r["oos_cagr"] for r in rows]
        fd = [r["full_max_dd"] for r in rows]
        print(
            f"  {label:24s}: Full CAGR [{min(fc)*100:+5.1f}%, {max(fc)*100:+5.1f}%] | "
            f"OOS CAGR [{min(oc)*100:+5.1f}%, {max(oc)*100:+5.1f}%] | "
            f"Full MaxDD [{min(fd)*100:+5.1f}%, {max(fd)*100:+5.1f}%]"
        )

    print(f"\n=== 40 ALTERNATE 3-YEAR CRYPTO TIMELINES (HARSH PANIC SLIPPAGE) ===")
    for k, v in part_a["alt_40_timelines_3yr_harsh"].items():
        print(
            f"  {k:16s} medCAGR={v['median_cagr']*100:+5.1f}%  p10={v['p10_cagr']*100:+6.1f}%  "
            f"win%={v['pct_positive']*100:4.0f}%  medDD={v['median_max_dd']*100:+6.1f}%  "
            f"p10DD={v['p10_worst_dd']*100:+6.1f}%  medSharpe={v['median_sharpe']:4.2f}  medTurn={v['median_turnover']:4.1f}x"
        )

    part_b = run_part_b_copula_twins_study(c_panel, us_panel)
    print("\n================ PART B: COPULA TWINS (VOL-GATED CASH VALVE + BREAKUP GUARD) ================")
    _print_table("CRYPTO 4-PAIR BASKET (15 bps)", part_b["crypto_twins"]["multi_pair_basket"]["base_bps"], "full")
    _print_table("CRYPTO 4-PAIR BASKET (15 bps)", part_b["crypto_twins"]["multi_pair_basket"]["base_bps"], "out_of_sample")
    _print_table("US 4-PAIR BASKET (10 bps)", part_b["us_stock_twins"]["multi_pair_basket"]["base_bps"], "full")
    _print_table("US 4-PAIR BASKET (10 bps)", part_b["us_stock_twins"]["multi_pair_basket"]["base_bps"], "out_of_sample")
    _print_table("US 4-PAIR BASKET (25 bps STRESS)", part_b["us_stock_twins"]["multi_pair_basket"]["stress_bps"], "out_of_sample")

    for pair_key in ("NVDA_vs_AMD", "V_vs_MA", "GLD_vs_GDX", "KO_vs_PEP"):
        _print_table(f"US PAIR: {pair_key} (10 bps)", part_b["us_stock_twins"]["per_pair"][pair_key]["base_bps"], "out_of_sample")

    payload = {"part_a_crypto_cycle": part_a, "part_b_copula_twins": part_b}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\nSaved full JSON results to {args.output}")


if __name__ == "__main__":
    main()
