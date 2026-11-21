"""Run Milestone #1: Survivor #1 Stability Heatmaps, VIX-Guarded Pension Blend & Indian NSE Proof."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from mfsm_sim.all_weather_core import (
    load_india_nse_panel,
    run_all_weather_blend_study,
    run_india_nse_validation,
    run_survivor1_stability_audit,
)
from mfsm_sim.structural_data import load_extended_etf_and_vix_radar


def _print_slice(title: str, strats: dict, key: str) -> None:
    print(f"\n=== {title} [{key}] ===")
    print(f"{'Strategy':32s} {'CAGR':>7s} {'MaxDD':>8s} {'Sharpe':>7s} {'Calmar':>7s} {'Cash%':>6s} {'Turn/y':>7s} {'2020/2022/2026':>24s}")
    for name, slices in strats.items():
        m = slices[key] if key in slices else slices
        cal = f"{m['calmar']:.2f}" if m.get("calmar") is not None else "  n/a"
        ar = m.get("annual_returns", {})
        y20 = f"{ar['2020']*100:+.1f}%" if "2020" in ar else "n/a"
        y22 = f"{ar['2022']*100:+.1f}%" if "2022" in ar else "n/a"
        y26 = f"{ar['2026']*100:+.1f}%" if "2026" in ar else "n/a"
        print(
            f"{name:32s} {m['cagr']*100:+6.1f}% {m['max_drawdown']*100:+7.1f}% "
            f"{m['sharpe']:7.2f} {cal:>7s} {m['avg_cash_weight']*100:5.1f}% "
            f"{m['ann_turnover']:7.2f} {y20:>7s}/{y22:>7s}/{y26:>7s}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/derived/milestone1_all_weather_india/result.json"),
    )
    args = parser.parse_args()

    us_panel, us_radar = load_extended_etf_and_vix_radar()

    # 1. Survivor #1 Parameter-Stability, Offset & Canary Audit
    stability = run_survivor1_stability_audit(us_panel, us_radar, cost_bps=10.0)
    s36 = stability["summary_36_grid"]
    spy_b = stability["benchmark_spy"]
    print("\n=== PART 1: SURVIVOR #1 PARAMETER-STABILITY AUDIT (36 GRID COMBOS, 10 BPS) ===")
    print(f"SPY Benchmark: Full {spy_b['full_cagr']*100:+.1f}% CAGR, {spy_b['full_max_dd']*100:+.1f}% MaxDD, Sharpe {spy_b['full_sharpe']:.2f} | OOS {spy_b['oos_cagr']*100:+.1f}%, {spy_b['oos_max_dd']*100:+.1f}%, Sharpe {spy_b['oos_sharpe']:.2f}")
    print(f"Beat SPY Sharpe: Full={s36['pct_beat_spy_sharpe_full']*100:.0f}% | OOS={s36['pct_beat_spy_sharpe_oos']*100:.0f}%")
    print(f"Cut SPY MaxDD >30% (Full) / >25% (OOS): Full={s36['pct_cut_spy_dd_by_30pct_full']*100:.0f}% | OOS={s36['pct_cut_spy_dd_by_25pct_oos']*100:.0f}%")
    print(f"Full CAGR range:   min={s36['min_full_cagr']*100:+.1f}%  median={s36['median_full_cagr']*100:+.1f}%  max={s36['max_full_cagr']*100:+.1f}%")
    print(f"Full MaxDD range:  worst={s36['worst_full_max_dd']*100:+.1f}%  median={s36['median_full_max_dd']*100:+.1f}%")
    print(f"Full Sharpe range: min={s36['min_full_sharpe']:.2f}  median={s36['median_full_sharpe']:.2f}")
    print(f"OOS  CAGR/Sharpe:  min={s36['min_oos_cagr']*100:+.1f}% (med {s36['median_oos_cagr']*100:+.1f}%) | minSharpe={s36['min_oos_sharpe']:.2f} (med {s36['median_oos_sharpe']:.2f})")

    print("\n-- Rebalance Start-Day Offset Audit (1-day vs 5-day staggered) --")
    for r in stability["offset_stagger_audit"]:
        print(f"  stagger={r['stagger_days']} offset={r['start_offset']:2d}: Full {r['full_cagr']*100:+5.1f}% DD {r['full_max_dd']*100:+5.1f}% Sh {r['full_sharpe']:.2f} | OOS {r['oos_cagr']*100:+5.1f}% DD {r['oos_max_dd']*100:+5.1f}% Sh {r['oos_sharpe']:.2f}")

    print("\n-- Canary Robustness --")
    for r in stability["canary_robustness"]:
        print(f"  {r['canary']:18s}: Full {r['full_cagr']*100:+5.1f}% DD {r['full_max_dd']*100:+5.1f}% Sh {r['full_sharpe']:.2f} NegYrs={r['neg_years_11']} | OOS {r['oos_cagr']*100:+5.1f}% DD {r['oos_max_dd']*100:+5.1f}% Sh {r['oos_sharpe']:.2f}")

    # 2. VIX-Guarded Pension & All-Weather Core Blend
    blend = run_all_weather_blend_study(us_panel, us_radar)
    print("\n=== PART 2: VIX-GUARDED PENSION & ALL-WEATHER CORE BLEND ===")
    print("Veto stats:", blend["pension_veto_stats"])
    print("Correlations:", {k: round(v, 3) for k, v in blend["correlations"].items()})
    _print_slice("US ALL-WEATHER BLEND (MOC 10 bps)", blend["moc_10bps"], "full")
    _print_slice("US ALL-WEATHER BLEND (MOC 10 bps)", blend["moc_10bps"], "out_of_sample")
    _print_slice("US ALL-WEATHER BLEND (25 bps STRESS)", blend["moc_25bps_stress"], "out_of_sample")
    _print_slice("HYBRID REALISTIC FRICTION (Core Next-Open + Pension MOC, Panic Slippage 2020-26)", blend["hybrid_realistic_2020_2026"], "full")

    # 3. Fresh 3rd Market: Indian NSE Spot ETFs
    in_panel, in_radar, repairs = load_india_nse_panel()
    india = run_india_nse_validation(in_panel, in_radar)
    print("\n=== PART 3: INDIAN NSE SPOT ETFs (2016–Nov 2026) ===")
    print(f"Data window: {india['date_range'][0]} -> {india['date_range'][1]} ({india['n_days']} NSE trading days)")
    print(f"Transparent Yahoo Split-Glitch Repairs ({len(repairs)}):", repairs)
    _print_slice("INDIA NSE SPOT ETFs (20 bps Delivery+STT)", india["delivery_20bps"], "full")
    _print_slice("INDIA NSE SPOT ETFs (20 bps Delivery+STT)", india["delivery_20bps"], "out_of_sample")
    _print_slice("INDIA NSE SPOT ETFs (35 bps STRESS)", india["stress_35bps"], "out_of_sample")
    _print_slice("INDIA NSE HARSH PANIC SLIPPAGE AT iNAV/CLOSE (2016–2026)", india["harsh_panic_slippage_2016_2026"], "full")
    ig = india["domestic_stability_12_grid"]
    print(
        f"India Domestic 12-Grid Stability: Beat NIFTY Sharpe Full={ig['pct_beat_nifty_sharpe_full']*100:.0f}% OOS={ig['pct_beat_nifty_sharpe_oos']*100:.0f}% | "
        f"Cut NIFTY DD >30%={ig['pct_cut_nifty_dd_by_30pct_full']*100:.0f}% | "
        f"Full CAGR [{ig['min_full_cagr']*100:+.1f}%, med {ig['median_full_cagr']*100:+.1f}%, {ig['max_full_cagr']*100:+.1f}%] | "
        f"OOS CAGR [min {ig['min_oos_cagr']*100:+.1f}%, med {ig['median_oos_cagr']*100:+.1f}%] | "
        f"MaxDD worst={ig['worst_full_max_dd']*100:+.1f}% (med {ig['median_full_max_dd']*100:+.1f}%)"
    )

    payload = {
        "part1_survivor1_stability": stability,
        "part2_all_weather_blend": blend,
        "part3_india_nse_repairs": repairs,
        "part3_india_nse": india,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\nSaved full JSON results to {args.output}")


if __name__ == "__main__":
    main()
