"""Behavioral World Simulator v2 Stress-Test Lab (All 5 Upgraded Forces).

Verifies that each new behavioral & plumbing regime behaves faithfully and tests
spot-only, long-only prototypes head-to-head against Buy & Hold and Blind Dip-Buy:
  1. HYPE_CYCLE: Euphoria Profit-Taker vs. Buy & Hold vs. Trend
  2. CROWD_TRAP: Liquidity-Sweep Bear-Trap Harvester vs. Blind Dip-Buy
  3. SCANDALS (50% PR Panic / 50% Structural Fraud): Patient Floor-Buyer vs. Day-1 Blind Dip-Buy
  4. MECHANICAL_PLUMBING: Gamma-Radar + Pension Calendar Harvester vs. Buy & Hold
  5. COUPLED_TWINS: Empirical-Copula Pair-Rotator + Macro Cash Valve vs. Hold A / Hold B / 50-50
"""

from __future__ import annotations

import argparse
import json
from math import sqrt
from pathlib import Path
from statistics import fmean

from mfsm_sim.world_v2 import (
    BehavioralBar,
    TwinBar,
    run_spot_behavioral_episode,
    run_spot_twins_episode,
    sample_behavioral_law,
    sample_twin_law,
)


# --- Single-asset spot-only prototype allocators (strictly [0.0, 1.0]) ---

def alloc_buy_and_hold(bars: tuple[BehavioralBar, ...], cur: float) -> float:
    return 1.0


def alloc_blind_dip_buyer(bars: tuple[BehavioralBar, ...], cur: float) -> float:
    if len(bars) < 6:
        return 0.0
    drop5 = bars[-1].mark / bars[-6].mark - 1.0
    if drop5 <= -0.04:
        return 1.0
    # Hold for rebounds, exit after price stabilizes above 15-tick mean
    mean15 = fmean(b.mark for b in bars[-15:])
    if cur > 0.5 and bars[-1].mark >= mean15 * 1.01:
        return 0.0
    return cur


def alloc_euphoria_cycle_harvester(bars: tuple[BehavioralBar, ...], cur: float) -> float:
    """Ride rising momentum, then SELL VERTICAL EUPHORIA into cash before FOMO exhausts."""
    if len(bars) < 22:
        return 0.0
    mark = bars[-1].mark
    sma20 = fmean(b.mark for b in bars[-20:])
    stretch = mark / sma20 - 1.0
    mom5 = mark / bars[-6].mark - 1.0

    # Take profits into vertical euphoria!
    if cur > 0.0 and (stretch >= 0.16 or (stretch >= 0.10 and bars[-1].signed_volume < 0.0)):
        return 0.0
    # Protect gains if momentum cracks while extended
    if cur > 0.0 and mark < sma20 * 0.99:
        return 0.0
    # Enter early breakout before euphoria gets stretched
    if cur == 0.0 and 0.02 <= stretch <= 0.09 and mom5 > 0.025 and bars[-1].signed_volume > 0.0:
        return 1.0
    return cur


def alloc_bear_trap_harvester(bars: tuple[BehavioralBar, ...], cur: float) -> float:
    """Detect the 3-step liquidity-sweep bear trap: sweep below support + vol spike + reclaim."""
    if len(bars) < 24:
        return 0.0
    # If holding, exit cleanly on target recovery or hard floor stop
    if cur > 0.0:
        # Look back up to 12 bars for entry low
        recent_low = min(b.mark for b in bars[-10:])
        sma20 = fmean(b.mark for b in bars[-20:])
        if bars[-1].mark >= sma20 * 0.998 or bars[-1].mark < recent_low * 0.985:
            return 0.0
        return 1.0

    # Check if within the last 3 bars price swept below rolling_low on heavy volume and is now reclaiming
    avg_vol = fmean(b.volume for b in bars[-20:-3]) or 1.0
    swept = any(
        b.mark < b.rolling_low * 0.995 and b.volume > 2.2 * avg_vol
        for b in bars[-4:-1]
    )
    reclaiming = bars[-1].mark > bars[-2].mark and bars[-1].signed_volume > 0.0
    if swept and reclaiming:
        return 1.0
    return 0.0


def alloc_patient_scandal_floor_buyer(bars: tuple[BehavioralBar, ...], cur: float) -> float:
    """4th-Dimension Scandal Rule: NEVER buy Day 1. Wait 3–7 ticks for floor hold, hard stop below low."""
    if len(bars) < 25:
        return 0.0
    # Find most recent headline alert
    alert_idx = None
    for idx in range(len(bars) - 1, max(-1, len(bars) - 25), -1):
        if bars[idx].headline_alert:
            alert_idx = idx
            break
    if alert_idx is None:
        return 0.0

    days_since = (len(bars) - 1) - alert_idx
    pre_alert_mark = bars[max(0, alert_idx - 1)].mark
    panic_window = bars[alert_idx:]
    panic_low = min(b.mark for b in panic_window)

    if cur > 0.0:
        # Hard stop if a fresh lower low breaks the panic floor (signals Structural Fraud!)
        if bars[-1].mark <= panic_low * 1.002 and bars[-1].signed_volume < 0.0:
            return 0.0
        # Exit after solid rebound or max 18-tick hold
        if bars[-1].mark >= pre_alert_mark * 0.97 or days_since >= 24:
            return 0.0
        return 1.0

    # Entry: strictly wait 4..8 ticks after Day-1 headline; require price NOT making new lows + net buying returning
    if 4 <= days_since <= 9:
        dropped_enough = bars[alert_idx].mark / pre_alert_mark - 1.0 <= -0.05
        floor_holding = (
            bars[-1].mark > panic_low * 1.01
            and bars[-2].mark >= panic_low * 1.001
            and bars[-1].signed_volume > 0.0
        )
        if dropped_enough and floor_holding:
            return 1.0
    return 0.0


def alloc_plumbing_radar_harvester(bars: tuple[BehavioralBar, ...], cur: float) -> float:
    """Low-churn Plumbing Harvester: sits in cash except during forced month-end pension buys
    or clean Molasses-mode dips (immediately exits to cash in Nitroglycerin mode).
    """
    if len(bars) < 22:
        return 0.0
    b = bars[-1]
    # Hard Nitroglycerin airbag: stay out of dealer-amplified crash zones
    if b.gamma_radar < -0.005:
        return 0.0
    # Month-end pension calendar window: buy forced pension inflow after a deep down-month
    if 0 < b.days_to_month_end <= 3 and b.month_to_date_return <= -0.03:
        return 1.0
    if cur > 0.0:
        # Exit cleanly right after month-end or once price mean-reverts back above 15-bar average
        sma15 = fmean(x.mark for x in bars[-15:])
        if b.days_to_month_end == 0 or b.mark >= sma15 * 1.005:
            return 0.0
        return cur
    # Molasses mode only: buy genuine dislocations (>2.5% below 15-bar mean) without daily churn
    sma15 = fmean(x.mark for x in bars[-15:])
    if b.gamma_radar > 0.01 and b.mark <= sma15 * 0.975:
        return 1.0
    return 0.0


# --- Coupled Twins spot-only allocators (return (w_a, w_b, w_cash) on unit simplex) ---

def twins_hold_a(bars: tuple[TwinBar, ...]) -> tuple[float, float, float]:
    return (1.0, 0.0, 0.0)


def twins_hold_b(bars: tuple[TwinBar, ...]) -> tuple[float, float, float]:
    return (0.0, 1.0, 0.0)


def twins_equal_50_50(bars: tuple[TwinBar, ...]) -> tuple[float, float, float]:
    return (0.5, 0.5, 0.0)


def twins_copula_rotator_with_cash_valve(bars: tuple[TwinBar, ...]) -> tuple[float, float, float]:
    """Empirical rank-copula relative-value spot rotator + shared-anchor macro cash escape hatch."""
    if len(bars) < 30:
        return (0.0, 0.0, 1.0)

    # 1. Macro Cash Valve: protect capital if shared twin basket is in a confirmed bear trend
    macro_now = bars[-1].macro_proxy
    macro_sma = fmean(b.macro_proxy for b in bars[-25:])
    macro_mom = macro_now / bars[-15].macro_proxy - 1.0
    if macro_now < macro_sma * 0.97 and macro_mom < -0.04:
        return (0.0, 0.0, 1.0)

    # 2. Empirical Copula conditional mispricing: rank today's spread within trailing 45-bar window
    win = bars[-45:]
    spreads = [b.spread_log for b in win]
    cur_s = spreads[-1]
    u_rank = sum(s <= cur_s for s in spreads) / len(spreads)  # Empirical CDF in (0, 1]

    # Guard against permanent structural decoupling: if spread exceeds extreme 3.5-sigma, step to cash!
    mu = fmean(spreads[:-1])
    sd = sqrt(fmean((s - mu) ** 2 for s in spreads[:-1])) or 1e-6
    z = (cur_s - mu) / sd
    if abs(z) > 4.2:
        return (0.0, 0.0, 1.0)

    # Rotate 100% spot inventory smoothly toward the abnormally cheap twin (never shorting!)
    if u_rank <= 0.20:
        return (0.90, 0.10, 0.0)  # Twin A is abnormally cheap vs Twin B -> rotate into A
    if u_rank >= 0.80:
        return (0.10, 0.90, 0.0)  # Twin B is abnormally cheap vs Twin A -> rotate into B
    return (0.50, 0.50, 0.0)


def _summarize(rows: list[dict]) -> dict:
    rets = [r["total_return"] for r in rows]
    dds = [r["max_drawdown"] for r in rows]
    worst5 = sorted(rets)[: max(1, len(rets) // 20)]
    return {
        "episodes": len(rows),
        "mean_return": fmean(rets),
        "win_rate": fmean(r > 0.0 for r in rets),
        "mean_max_dd": fmean(dds),
        "worst_5pct_return": fmean(worst5),
        "avg_cash": fmean(r["avg_cash_fraction"] for r in rows),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episodes", type=int, default=80)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    n = args.episodes
    report: dict = {}

    # 1. HYPE_CYCLE
    hype = {}
    for name, fn in [
        ("buy_and_hold", alloc_buy_and_hold),
        ("euphoria_cycle_harvester", alloc_euphoria_cycle_harvester),
    ]:
        hype[name] = _summarize([
            run_spot_behavioral_episode(sample_behavioral_law("HYPE_CYCLE", s), s, fn)
            for s in range(n)
        ])
    report["hype_cycle"] = hype

    # 2. CROWD_TRAP
    trap = {}
    for name, fn in [
        ("buy_and_hold", alloc_buy_and_hold),
        ("blind_dip_buyer", alloc_blind_dip_buyer),
        ("bear_trap_harvester", alloc_bear_trap_harvester),
    ]:
        trap[name] = _summarize([
            run_spot_behavioral_episode(sample_behavioral_law("CROWD_TRAP", s), s, fn)
            for s in range(n)
        ])
    report["crowd_trap"] = trap

    # 3. TWO KINDS OF SCANDALS (50% PR Panic + 50% Structural Fraud — unknown to strategy!)
    scandal = {}
    for name, fn in [
        ("buy_and_hold", alloc_buy_and_hold),
        ("blind_day1_dip_buyer", alloc_blind_dip_buyer),
        ("patient_scandal_floor_buyer", alloc_patient_scandal_floor_buyer),
    ]:
        rows = []
        for s in range(n):
            reg = "SCANDAL_PR_PANIC" if s % 2 == 0 else "SCANDAL_STRUCTURAL_FRAUD"
            rows.append(run_spot_behavioral_episode(sample_behavioral_law(reg, s), s, fn))
        scandal[name] = _summarize(rows)
    report["two_kinds_of_scandals"] = scandal

    # 4. MECHANICAL_PLUMBING
    plumb = {}
    for name, fn in [
        ("buy_and_hold", alloc_buy_and_hold),
        ("blind_dip_buyer", alloc_blind_dip_buyer),
        ("plumbing_radar_harvester", alloc_plumbing_radar_harvester),
    ]:
        plumb[name] = _summarize([
            run_spot_behavioral_episode(sample_behavioral_law("MECHANICAL_PLUMBING", s), s, fn)
            for s in range(n)
        ])
    report["mechanical_plumbing"] = plumb

    # 5. COUPLED_TWINS (includes bear crashes + 15% permanent decoupling risk)
    twins = {}
    for name, fn in [
        ("hold_twin_a", twins_hold_a),
        ("hold_twin_b", twins_hold_b),
        ("passive_50_50", twins_equal_50_50),
        ("copula_rotator_plus_cash_valve", twins_copula_rotator_with_cash_valve),
    ]:
        twins[name] = _summarize([
            run_spot_twins_episode(sample_twin_law(s), s, fn)
            for s in range(n)
        ])
    report["coupled_twins"] = twins

    for section, table in report.items():
        print(f"\n=== WORLD v2 STRESS TEST: {section.upper()} ({n} episodes) ===")
        for name, m in table.items():
            print(
                f"  {name:32s} mean={m['mean_return']*100:+6.2f}%  win={m['win_rate']*100:5.1f}%  "
                f"avgDD={m['mean_max_dd']*100:+6.2f}%  worst5%={m['worst_5pct_return']*100:+6.2f}%  "
                f"cash={m['avg_cash']*100:5.1f}%"
            )

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
