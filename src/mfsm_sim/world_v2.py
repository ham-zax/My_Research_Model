"""Behavioral & Structural World Simulator v2 (The 4th-Dimension Wind Tunnel).

Upgrades the single-mood legacy simulator with five realistic modern market forces
grounded in 2024–2026 research, strictly supporting long-only spot cash execution
(zero short selling, zero leverage, zero lookahead):

1. Hype Waves & FOMO Spirals (Halperin, arXiv:2611.01185, Oct 2026):
   Rising prices recruit finite FOMO cash, stretching price far above fair value
   until late buyers run out of ammo and panic-unwind.
2. Reflexive Crowd Traps (Liquidity Sweeps & Failed Breakouts):
   Clustered retail stops below rolling support floors trigger violent stop-hunt
   flushes followed by anchored snap-backs (Bear Traps) and FOMO breakout failures
   (Bull Traps).
3. Two Kinds of Scandals (Temporary PR Panic vs. Permanent Structural Fraud):
   Both look nearly identical on Day 1; PR panics exhaust forced selling within
   days and rebound, while structural frauds bleed in multi-wave lower lows.
4. Mechanical Plumbing Flows (Harvey et al., NBER w33554, 2025; Zhao, arXiv:2608.03703,
   Aug 2026; 0DTE Gamma-Flip dealer hedging):
   - Gamma-Flip switch: Molasses (mean-reverting) above flip vs. Nitroglycerin
     (amplifying) below flip, published as a read-only weather radar.
   - Forced Leveraged-ETF rebalancing flow proportional to prior return.
   - Scheduled month-end pension rebalancing flows against period drift.
5. Coupled Asset Twins (Nonlinear Lower-Tail Copula + Shared Anchor + Cash Escape):
   Two spot twins sharing a latent macro anchor with asymmetric panic coupling,
   idiosyncratic liquidity dislocations, and occasional decoupling shocks.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import exp, isfinite, sqrt
from random import Random
from statistics import fmean


REGIMES_V2 = (
    "HYPE_CYCLE",
    "CROWD_TRAP",
    "SCANDAL_PR_PANIC",
    "SCANDAL_STRUCTURAL_FRAUD",
    "MECHANICAL_PLUMBING",
)


def _clamp(val: float, lo: float, hi: float) -> float:
    return lo if val < lo else hi if val > hi else val


def _safe_exp(x: float) -> float:
    return exp(_clamp(x, -2.5, 2.5))


@dataclass(frozen=True)
class BehavioralLaw:
    """Structural parameters for one Behavioral World v2 episode."""

    regime: str
    ticks: int = 160
    initial_value: float = 100.0
    impact: float = 0.0012
    value_volatility: float = 0.0035
    anchor_speed: float = 0.25
    buyer_speed: float = 120.0
    noise_scale: float = 3.0

    # 1. Hype Wave & FOMO Spiral parameters
    hype_trigger_tick: int | None = None
    hype_catalyst: float = 0.0        # Initial positive narrative spark
    fomo_sensitivity: float = 0.0     # How strongly momentum recruits FOMO buyers
    fomo_initial_cash: float = 0.0    # Finite pool of late-arriving FOMO cash
    euphoria_stretch: float = 0.30    # Overvaluation stretch where FOMO unwinds

    # 2. Reflexive Crowd Trap parameters
    trap_tick: int | None = None
    trap_kind: str = "none"           # "bear_trap" | "bull_trap" | "genuine_breakdown" | "none"
    level_window: int = 20
    stop_cluster_units: float = 0.0   # Clustered stops sitting behind visible level

    # 3. Two Kinds of Scandals
    scandal_tick: int | None = None
    scandal_kind: str = "none"        # "pr_panic" | "structural_fraud" | "none"
    scandal_day1_dump: float = 0.0    # Initial Day-1 panic selling wave (identical look!)
    scandal_value_hit: float = 0.0    # Total fundamental value destruction
    scandal_drip_ticks: int = 20      # Multi-wave bleed duration for structural fraud

    # 4. Mechanical Plumbing Flows
    gamma_flip_ratio: float = 0.96    # Flip line as fraction of rolling 20-tick mean
    dealer_gamma_strength: float = 0.0  # >0: dampens above flip, amplifies below flip
    letf_flow_strength: float = 0.0   # Forced leveraged-ETF momentum rebalance flow
    pension_period: int = 21          # Calendar month length in ticks
    pension_window: int = 3           # Final ticks of month where pensions rebalance
    pension_strength: float = 0.0     # Strength of forced counter-drift rebalancing


@dataclass(frozen=True)
class BehavioralState:
    tick: int
    value: float
    anchor: float
    dealer_inventory: float           # Effective net inventory (>0 = dealer long/price depressed)
    fomo_cash: float
    fomo_units: float
    fomo_unwinding: bool
    trap_fired: bool
    trap_reclaim_countdown: int
    scandal_panic_units: float
    scandal_drip_remaining: int
    prev_mark: float
    prev_return: float
    month_start_mark: float
    mark_history: tuple[float, ...]


@dataclass(frozen=True)
class BehavioralBar:
    """Strictly causal public market bar — never leaks hidden fair value or regime."""

    tick: int
    mark: float
    volume: float
    signed_volume: float
    rolling_low: float                # Visible crowd support level (trailing window)
    rolling_high: float               # Visible crowd resistance level (trailing window)
    gamma_radar: float                # Read-only options radar: >0 Molasses, <0 Nitroglycerin
    days_to_month_end: int            # Public calendar: 0..pension_period-1
    month_to_date_return: float       # Public period drift used by pension calendars
    headline_alert: bool              # Public scandal/catalyst news flag (type stays HIDDEN!)


def initial_behavioral_state(law: BehavioralLaw) -> BehavioralState:
    return BehavioralState(
        tick=0,
        value=law.initial_value,
        anchor=law.initial_value,
        dealer_inventory=0.0,
        fomo_cash=law.fomo_initial_cash,
        fomo_units=0.0,
        fomo_unwinding=False,
        trap_fired=False,
        trap_reclaim_countdown=0,
        scandal_panic_units=law.scandal_day1_dump * 2.5 if law.scandal_kind != "none" else 0.0,
        scandal_drip_remaining=law.scandal_drip_ticks if law.scandal_kind == "structural_fraud" else 0,
        prev_mark=law.initial_value,
        prev_return=0.0,
        month_start_mark=law.initial_value,
        mark_history=(law.initial_value,),
    )


def _behavioral_mark(anchor: float, inventory: float, impact: float) -> float:
    return anchor * _safe_exp(-impact * inventory)


def step_behavioral_world(
    state: BehavioralState,
    law: BehavioralLaw,
    rng: Random,
    trader_signed_units: float = 0.0,
) -> tuple[BehavioralState, BehavioralBar]:
    """Advance one tick of Behavioral World v2 with explicit order-flow accounting."""
    tick = state.tick
    value = state.value
    anchor = state.anchor
    inv = state.dealer_inventory
    fomo_cash = state.fomo_cash
    fomo_units = state.fomo_units
    fomo_unwinding = state.fomo_unwinding
    trap_fired = state.trap_fired
    trap_reclaim = state.trap_reclaim_countdown
    scandal_panic = state.scandal_panic_units
    scandal_drip = state.scandal_drip_remaining

    # Visible levels strictly BEFORE today's tick moves
    hist = state.mark_history[-law.level_window:]
    rolling_low = min(hist)
    rolling_high = max(hist)
    rolling_mean = fmean(hist)
    gamma_flip_line = rolling_mean * law.gamma_flip_ratio

    # 1. Fundamental value update (random walk + regime shocks)
    value *= _safe_exp(law.value_volatility * rng.gauss(0.0, 1.0))
    headline_alert = False

    if law.hype_trigger_tick is not None and tick == law.hype_trigger_tick:
        # Modest real positive catalyst sparks narrative attention
        value *= (1.0 + law.hype_catalyst)
        headline_alert = True

    if law.scandal_tick is not None and tick == law.scandal_tick:
        headline_alert = True
        if law.scandal_kind == "pr_panic":
            # Tiny fundamental dent (1-3%), huge emotional overreaction
            value *= (1.0 - law.scandal_value_hit)
        elif law.scandal_kind == "structural_fraud":
            # First hit of a genuine collapse, followed by multi-tick bad-news drips
            value *= (1.0 - 0.35 * law.scandal_value_hit)
    elif (
        law.scandal_kind == "structural_fraud"
        and law.scandal_tick is not None
        and tick > law.scandal_tick
        and scandal_drip > 0
    ):
        # Ongoing negative revelations (auditors, guidance cuts, insider exits)
        per_tick_hit = (0.65 * law.scandal_value_hit) / max(1, law.scandal_drip_ticks)
        value *= max(0.5, 1.0 - per_tick_hit)
        scandal_drip -= 1
        if scandal_drip % 5 == 0:
            headline_alert = True

    anchor = anchor + law.anchor_speed * (value - anchor)

    # Accumulate gross volume and net signed buy/sell flow (>0 = net buying, <0 = net selling)
    gross_vol = 0.0
    signed_vol = 0.0

    def apply_flow(order: float) -> None:
        nonlocal inv, gross_vol, signed_vol
        # Positive order = market buys from dealer -> dealer inventory decreases -> price rises
        inv = _clamp(inv - order, -800.0, 800.0)
        gross_vol += abs(order)
        signed_vol += order

    # 2. Outside spot trader's order (decided strictly from prior public bars)
    if trader_signed_units != 0.0:
        apply_flow(trader_signed_units)

    current_mark = _behavioral_mark(anchor, inv, law.impact)

    # 3. Hype Wave & FOMO Spiral (Halperin reflexivity: momentum recruits finite cash, then exhausts)
    if law.fomo_sensitivity > 0.0 and law.hype_trigger_tick is not None and tick >= law.hype_trigger_tick:
        mom5 = (
            current_mark / state.mark_history[-min(5, len(state.mark_history))] - 1.0
        )
        stretch = current_mark / max(1e-6, value) - 1.0
        if not fomo_unwinding:
            # Trigger unwind once FOMO cash runs low OR euphoria stretches too far above value
            if (fomo_cash < 0.12 * law.fomo_initial_cash and fomo_units > 1.0) or (
                stretch >= law.euphoria_stretch and fomo_units > 1.0
            ):
                fomo_unwinding = True
            elif (mom5 > 0.005 or tick == law.hype_trigger_tick) and fomo_cash > 0.0:
                spark = max(mom5, 0.04 if tick == law.hype_trigger_tick else 0.0)
                desired_units = law.fomo_sensitivity * spark * 220.0
                affordable = fomo_cash / max(1e-6, current_mark)
                bought = min(desired_units, affordable, 65.0)
                fomo_cash -= bought * current_mark
                fomo_units += bought
                apply_flow(bought)
        if fomo_unwinding and fomo_units > 0.0:
            # Violent panic unwind of late FOMO buyers
            dump = min(fomo_units, max(12.0, 0.28 * fomo_units))
            fomo_units -= dump
            apply_flow(-dump)
            if fomo_units <= 0.5:
                fomo_units = 0.0
                fomo_unwinding = False

    # 4. Reflexive Crowd Traps (Stop-Hunt Sweep & Snap-Back vs. Genuine Breakdown)
    if law.trap_tick is not None and law.trap_kind != "none":
        if tick == law.trap_tick and not trap_fired:
            trap_fired = True
            if law.trap_kind == "bear_trap":
                # Push below visible rolling_low triggers clustered retail stops all at once
                apply_flow(-law.stop_cluster_units)
                trap_reclaim = 4
            elif law.trap_kind == "bull_trap":
                # Fake breakout above rolling_high sucks in chasers, then traps them
                apply_flow(law.stop_cluster_units)
                trap_reclaim = 4
            elif law.trap_kind == "genuine_breakdown":
                # Real fundamental break below support: value drops AND stops cascade with no reclaim
                value *= 0.88
                anchor = anchor + law.anchor_speed * (value - anchor)
                apply_flow(-law.stop_cluster_units)
                trap_reclaim = 4
        elif trap_reclaim > 0:
            reclaim_flow = 0.42 * law.stop_cluster_units
            if law.trap_kind == "bear_trap":
                # Weak hands washed out -> anchored buyers reclaim the broken floor
                apply_flow(reclaim_flow)
            elif law.trap_kind == "bull_trap":
                apply_flow(-1.15 * reclaim_flow)
            elif law.trap_kind == "genuine_breakdown":
                # Follow-through selling pushes price to lower lows (punishes blind dip-buying!)
                apply_flow(-0.35 * reclaim_flow)
            trap_reclaim -= 1

    # 5. Scandal Panic Selling (Day 1 looks identical for PR Panic vs. Structural Fraud!)
    if law.scandal_tick is not None and law.scandal_kind != "none" and tick >= law.scandal_tick:
        if tick == law.scandal_tick:
            apply_flow(-law.scandal_day1_dump)
            scandal_panic = max(0.0, scandal_panic - law.scandal_day1_dump)
        elif law.scandal_kind == "pr_panic" and tick <= law.scandal_tick + 3 and scandal_panic > 0.0:
            # Aftershocks taper rapidly over 3 ticks as forced emotional sellers exhaust ammo
            aftershock = min(scandal_panic, 0.35 * law.scandal_day1_dump * (0.65 ** (tick - law.scandal_tick - 1)))
            scandal_panic -= aftershock
            apply_flow(-aftershock)
        elif law.scandal_kind == "structural_fraud" and scandal_drip > 0:
            # Persistent institutional distribution as real fraud unfolds
            steady_sell = 0.22 * law.scandal_day1_dump
            apply_flow(-steady_sell)

    # 6. Mechanical Plumbing Flows (Gamma Flip + Leveraged ETF Rebalance + Pension Calendar)
    current_mark = _behavioral_mark(anchor, inv, law.impact)
    gamma_radar = (current_mark - gamma_flip_line) / max(1e-6, gamma_flip_line)

    if law.dealer_gamma_strength > 0.0:
        # Above flip (>0): Molasses (hedging pushes AGAINST prior return -> dampens swings)
        # Below flip (<0): Nitroglycerin (hedging pushes WITH prior return -> amplifies crashes)
        if gamma_radar >= 0.0:
            hedge_flow = -law.dealer_gamma_strength * state.prev_return * 450.0
        else:
            hedge_flow = +law.dealer_gamma_strength * state.prev_return * 600.0
        apply_flow(_clamp(hedge_flow, -55.0, 55.0))

    if law.letf_flow_strength > 0.0 and abs(state.prev_return) > 0.008:
        # Mandated Leveraged-ETF closing flow pushes in the SAME direction as the prior big move
        letf_flow = law.letf_flow_strength * state.prev_return * 550.0
        apply_flow(_clamp(letf_flow, -50.0, 50.0))

    month_pos = tick % law.pension_period
    month_start_mark = current_mark if month_pos == 0 else state.month_start_mark
    days_to_month_end = (law.pension_period - 1) - month_pos
    mtd_ret = current_mark / max(1e-6, month_start_mark) - 1.0

    if law.pension_strength > 0.0 and days_to_month_end < law.pension_window:
        # Pensions rebalance AGAINST the month-to-date drift (buy after down-month, sell after up-month)
        if abs(mtd_ret) > 0.025:
            pension_flow = -law.pension_strength * mtd_ret * 380.0
            apply_flow(_clamp(pension_flow, -60.0, 60.0))

    # 7. Anchored fundamental buyers (re-enter when mark is displaced from true value)
    current_mark = _behavioral_mark(anchor, inv, law.impact)
    dislocation = 1.0 - current_mark / max(1e-6, value)
    if abs(dislocation) > 0.002:
        buyer_flow = law.buyer_speed * dislocation
        apply_flow(_clamp(buyer_flow, -45.0, 45.0))

    # 8. Two-sided market noise
    if law.noise_scale > 0.0:
        apply_flow(law.noise_scale * rng.gauss(0.0, 1.0))

    new_mark = _behavioral_mark(anchor, inv, law.impact)
    new_ret = new_mark / max(1e-6, state.prev_mark) - 1.0
    published_gamma_radar = (new_mark - gamma_flip_line) / max(1e-6, gamma_flip_line)
    new_hist = (state.mark_history + (new_mark,))[-max(law.level_window, 25):]

    next_state = BehavioralState(
        tick=tick + 1,
        value=value,
        anchor=anchor,
        dealer_inventory=inv,
        fomo_cash=fomo_cash,
        fomo_units=fomo_units,
        fomo_unwinding=fomo_unwinding,
        trap_fired=trap_fired,
        trap_reclaim_countdown=trap_reclaim,
        scandal_panic_units=scandal_panic,
        scandal_drip_remaining=scandal_drip,
        prev_mark=new_mark,
        prev_return=new_ret,
        month_start_mark=month_start_mark,
        mark_history=new_hist,
    )
    bar = BehavioralBar(
        tick=tick + 1,
        mark=new_mark,
        volume=gross_vol,
        signed_volume=signed_vol,
        rolling_low=rolling_low,
        rolling_high=rolling_high,
        gamma_radar=published_gamma_radar,
        days_to_month_end=days_to_month_end,
        month_to_date_return=mtd_ret,
        headline_alert=headline_alert,
    )
    return next_state, bar


def sample_behavioral_law(regime: str, seed: int) -> BehavioralLaw:
    """Sample a realistic episode from one of the 5 Behavioral World v2 regimes."""
    if regime not in REGIMES_V2:
        raise ValueError(f"unknown regime {regime}; expected one of {REGIMES_V2}")
    rng = Random(f"mfsm-world-v2/{regime}/{seed}")
    shock = rng.randint(35, 65)

    if regime == "HYPE_CYCLE":
        return BehavioralLaw(
            regime=regime,
            ticks=160,
            hype_trigger_tick=shock,
            hype_catalyst=rng.uniform(0.03, 0.07),
            fomo_sensitivity=rng.uniform(1.0, 1.8),
            fomo_initial_cash=rng.uniform(35_000.0, 65_000.0),
            euphoria_stretch=rng.uniform(0.24, 0.42),
            buyer_speed=rng.uniform(80.0, 140.0),
            noise_scale=rng.uniform(2.0, 4.0),
        )
    if regime == "CROWD_TRAP":
        roll = rng.random()
        kind = "bear_trap" if roll < 0.45 else ("genuine_breakdown" if roll < 0.80 else "bull_trap")
        return BehavioralLaw(
            regime=regime,
            ticks=150,
            trap_tick=shock,
            trap_kind=kind,
            level_window=20,
            stop_cluster_units=rng.uniform(55.0, 95.0),
            buyer_speed=rng.uniform(110.0, 170.0),
            noise_scale=rng.uniform(2.0, 3.5),
        )
    if regime == "SCANDAL_PR_PANIC":
        return BehavioralLaw(
            regime=regime,
            ticks=150,
            scandal_tick=shock,
            scandal_kind="pr_panic",
            scandal_day1_dump=rng.uniform(75.0, 115.0),
            scandal_value_hit=rng.uniform(0.01, 0.035),
            buyer_speed=rng.uniform(100.0, 150.0),
            noise_scale=rng.uniform(2.0, 3.5),
        )
    if regime == "SCANDAL_STRUCTURAL_FRAUD":
        return BehavioralLaw(
            regime=regime,
            ticks=150,
            scandal_tick=shock,
            scandal_kind="structural_fraud",
            scandal_day1_dump=rng.uniform(75.0, 115.0),
            scandal_value_hit=rng.uniform(0.28, 0.45),
            scandal_drip_ticks=rng.randint(18, 28),
            buyer_speed=rng.uniform(90.0, 130.0),
            noise_scale=rng.uniform(2.0, 3.5),
        )
    # MECHANICAL_PLUMBING
    return BehavioralLaw(
        regime=regime,
        ticks=168,  # 8 full 21-tick calendar months
        gamma_flip_ratio=rng.uniform(0.95, 0.98),
        dealer_gamma_strength=rng.uniform(0.6, 1.1),
        letf_flow_strength=rng.uniform(0.4, 0.8),
        pension_period=21,
        pension_window=3,
        pension_strength=rng.uniform(0.8, 1.4),
        buyer_speed=rng.uniform(80.0, 130.0),
        noise_scale=rng.uniform(3.0, 5.0),
    )


def run_spot_behavioral_episode(
    law: BehavioralLaw,
    seed: int,
    allocator,
    *,
    initial_cash: float = 10_000.0,
    fee_bps: float = 10.0,
    max_trade_impact_units: float = 5.0,
) -> dict:
    """Run a strictly spot-only long-only cash strategy over one Behavioral World v2 episode.

    ``allocator(bars, current_alloc)`` receives ONLY the causal list of past ``BehavioralBar``
    objects up to the previous close and returns target spot cash fraction in ``[0.0, 1.0]``.
    Zero shorting, zero leverage, zero lookahead.
    """
    rng = Random(f"mfsm-world-v2/draws/{law.regime}/{seed}")
    state = initial_behavioral_state(law)
    bars: list[BehavioralBar] = []

    cash = initial_cash
    units = 0.0
    fee_rate = fee_bps / 10_000.0
    peak_equity = initial_cash
    max_drawdown = 0.0
    turnover_notional = 0.0
    cash_fractions: list[float] = []

    for _ in range(law.ticks):
        if bars:
            prev_mark = bars[-1].mark
            equity_before = cash + units * prev_mark
            current_alloc = (units * prev_mark) / max(1e-9, equity_before)
            target_alloc = float(allocator(tuple(bars), current_alloc))
            if not isfinite(target_alloc) or target_alloc < 0.0 or target_alloc > 1.0:
                raise ValueError(f"spot-only allocation must lie in [0, 1], got {target_alloc}")
            target_units = (target_alloc * equity_before) / max(1e-9, prev_mark)
            delta_units = target_units - units
            # Clamp market-impact feedback to realistic retail size while executing full portfolio change
            impact_units = _clamp(delta_units * 0.05, -max_trade_impact_units, max_trade_impact_units)
        else:
            target_alloc = 0.0
            delta_units = 0.0
            impact_units = 0.0

        state, bar = step_behavioral_world(state, law, rng, trader_signed_units=impact_units)
        bars.append(bar)

        # Execute strictly at the newly realized tick mark with explicit spot fee & no margin
        if delta_units > 0.0:
            affordable_units = cash / (bar.mark * (1.0 + fee_rate))
            bought = min(delta_units, affordable_units)
            cost = bought * bar.mark
            fee = cost * fee_rate
            cash = max(0.0, cash - cost - fee)
            units += bought
            turnover_notional += cost
        elif delta_units < 0.0:
            sold = min(-delta_units, units)  # Physically impossible to sell more than owned spot units
            proceeds = sold * bar.mark
            fee = proceeds * fee_rate
            cash += proceeds - fee
            units = max(0.0, units - sold)
            turnover_notional += proceeds

        equity = cash + units * bar.mark
        peak_equity = max(peak_equity, equity)
        max_drawdown = min(max_drawdown, equity / peak_equity - 1.0)
        cash_fractions.append(cash / max(1e-9, equity))

    final_equity = cash + units * bars[-1].mark
    return {
        "regime": law.regime,
        "seed": seed,
        "total_return": final_equity / initial_cash - 1.0,
        "max_drawdown": max_drawdown,
        "avg_cash_fraction": fmean(cash_fractions),
        "turnover_multiple": turnover_notional / initial_cash,
        "final_mark": bars[-1].mark,
        "peak_mark": max(b.mark for b in bars),
        "trough_mark": min(b.mark for b in bars),
        "bars": tuple(bars),
    }


# ---------------------------------------------------------------------------
# Force 5: Coupled Asset Twins (Nonlinear Lower-Tail Copula + Shared Anchor)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TwinLaw:
    """Two spot assets sharing a latent macro anchor + asymmetric panic coupling."""

    ticks: int = 180
    macro_drift: float = 0.0
    macro_vol: float = 0.012
    macro_crash_tick: int | None = None
    macro_crash_depth: float = 0.0    # Shared bear-market drop hitting BOTH twins
    idio_vol: float = 0.016
    mean_reversion_speed: float = 0.22  # Coupling pull back toward shared anchor
    lower_tail_coupling: float = 0.65   # Extra crash correlation (Clayton-style tail panic)
    dislocation_tick: int | None = None
    dislocation_asset: int = 0          # 0 = Twin A, 1 = Twin B
    dislocation_size: float = 0.0       # Temporary single-twin liquidity drop
    decouple_permanent: bool = False    # True = broken twin (one twin permanently impaired)


@dataclass(frozen=True)
class TwinBar:
    tick: int
    mark_a: float
    mark_b: float
    spread_log: float                 # log(mark_a / mark_b)
    macro_proxy: float                # Equal-weight basket index (strictly public)


def sample_twin_law(seed: int, *, include_bear_crash: bool = True, break_prob: float = 0.15) -> TwinLaw:
    rng = Random(f"mfsm-twins-v2/{seed}")
    has_crash = include_bear_crash and (rng.random() < 0.45)
    return TwinLaw(
        ticks=180,
        macro_drift=rng.uniform(-0.0005, 0.0008),
        macro_vol=rng.uniform(0.010, 0.018),
        macro_crash_tick=rng.randint(55, 110) if has_crash else None,
        macro_crash_depth=rng.uniform(0.22, 0.42) if has_crash else 0.0,
        idio_vol=rng.uniform(0.014, 0.024),
        mean_reversion_speed=rng.uniform(0.15, 0.30),
        lower_tail_coupling=rng.uniform(0.50, 0.85),
        dislocation_tick=rng.randint(25, 140),
        dislocation_asset=rng.choice((0, 1)),
        dislocation_size=rng.uniform(0.08, 0.18),
        decouple_permanent=rng.random() < break_prob,
    )


def simulate_coupled_twins(law: TwinLaw, seed: int) -> tuple[TwinBar, ...]:
    """Generate a deterministic Coupled Twins trajectory with nonlinear tail coupling."""
    rng = Random(f"mfsm-twins-v2/draws/{seed}")
    macro = 100.0
    dev_a = 0.0   # log deviation of Twin A from shared macro anchor
    dev_b = 0.0   # log deviation of Twin B from shared macro anchor
    perm_shift_a = 0.0
    perm_shift_b = 0.0

    crash_ticks_left = 18 if law.macro_crash_tick is not None else 0
    bars: list[TwinBar] = []

    for tick in range(law.ticks):
        z_m = rng.gauss(0.0, 1.0)
        crash_drag = 0.0
        if law.macro_crash_tick is not None and tick >= law.macro_crash_tick and crash_ticks_left > 0:
            crash_drag = -law.macro_crash_depth / 18.0
            crash_ticks_left -= 1

        macro *= _safe_exp(law.macro_drift + law.macro_vol * z_m + crash_drag)

        # Asymmetric lower-tail copula shock: when macro plunges (z_m < -1.2), both twins panic together
        tail_shock = 0.0
        if z_m < -1.2:
            tail_shock = law.lower_tail_coupling * law.idio_vol * (z_m + 1.2)

        eps_a = law.idio_vol * rng.gauss(0.0, 1.0)
        eps_b = law.idio_vol * rng.gauss(0.0, 1.0)

        # Mean-reversion coupling pull toward each other (around any permanent structural shift)
        rel_gap = (dev_a - perm_shift_a) - (dev_b - perm_shift_b)
        pull = law.mean_reversion_speed * 0.5 * rel_gap
        dev_a = dev_a - pull + eps_a + tail_shock
        dev_b = dev_b + pull + eps_b + tail_shock

        if law.dislocation_tick is not None and tick == law.dislocation_tick:
            if law.dislocation_asset == 0:
                dev_a -= law.dislocation_size
                if law.decouple_permanent:
                    perm_shift_a -= law.dislocation_size
            else:
                dev_b -= law.dislocation_size
                if law.decouple_permanent:
                    perm_shift_b -= law.dislocation_size

        mark_a = macro * _safe_exp(dev_a)
        mark_b = macro * _safe_exp(dev_b)
        bars.append(
            TwinBar(
                tick=tick + 1,
                mark_a=mark_a,
                mark_b=mark_b,
                spread_log=dev_a - dev_b,
                macro_proxy=0.5 * (mark_a + mark_b),
            )
        )
    return tuple(bars)


def run_spot_twins_episode(
    law: TwinLaw,
    seed: int,
    allocator,
    *,
    initial_cash: float = 10_000.0,
    fee_bps: float = 15.0,
) -> dict:
    """Strictly spot-only long-only execution over Coupled Twins: weights (w_a, w_b, w_cash)."""
    bars = simulate_coupled_twins(law, seed)
    fee_rate = fee_bps / 10_000.0
    cash = initial_cash
    units_a = 0.0
    units_b = 0.0
    peak_eq = initial_cash
    max_dd = 0.0
    turnover = 0.0
    cash_fracs: list[float] = []

    for i, bar in enumerate(bars):
        if i == 0:
            wa, wb, wc = 0.0, 0.0, 1.0
        else:
            wa, wb, wc = allocator(bars[:i])
            if (
                any(not isfinite(x) or x < -1e-9 for x in (wa, wb, wc))
                or abs((wa + wb + wc) - 1.0) > 1e-5
            ):
                raise ValueError(f"twin spot weights must be on unit simplex, got {(wa, wb, wc)}")

        eq_before = cash + units_a * bar.mark_a + units_b * bar.mark_b
        # Rebalance at bar.mark_a / bar.mark_b (decided strictly from bars[:i]!)
        target_a_val = wa * eq_before
        target_b_val = wb * eq_before
        cur_a_val = units_a * bar.mark_a
        cur_b_val = units_b * bar.mark_b
        traded_notional = abs(target_a_val - cur_a_val) + abs(target_b_val - cur_b_val)
        fees = traded_notional * fee_rate
        eq_after = max(0.0, eq_before - fees)
        units_a = (wa * eq_after) / max(1e-9, bar.mark_a)
        units_b = (wb * eq_after) / max(1e-9, bar.mark_b)
        cash = wc * eq_after

        turnover += traded_notional
        peak_eq = max(peak_eq, eq_after)
        max_dd = min(max_dd, eq_after / max(1e-9, peak_eq) - 1.0)
        cash_fracs.append(wc)

    final_eq = cash + units_a * bars[-1].mark_a + units_b * bars[-1].mark_b
    return {
        "seed": seed,
        "decoupled": law.decouple_permanent,
        "had_crash": law.macro_crash_tick is not None,
        "total_return": final_eq / initial_cash - 1.0,
        "max_drawdown": max_dd,
        "avg_cash_fraction": fmean(cash_fracs),
        "turnover_multiple": turnover / initial_cash,
    }
