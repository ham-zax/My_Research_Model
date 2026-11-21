"""Extensible, strictly causal feature registry synthesizing 2024–2026 research.

Every extractor receives ONLY the public tape up to the decision tick (never
future rows and never hidden state). Feature groups can be enabled, disabled,
or registered dynamically for clean ablation experiments:

- ``core_tape``: Baseline causal tape summaries (return, flow, pre-shock vol/impact).
- ``illusion_of_liquidity``: Net-vs-gross directional volume persistence and
  volatility-per-net-flow impact (van der Beck, Bretscher & Fu, HBS Apr 2026).
- ``risk_absorption``: Cumulative residual supply pressure, volatility-weighted
  absorption cost, and selling exhaustion (Ziyao Wang, arXiv:2605.30672, May 2026).
- ``liquidity_recovery``: Early-vs-late price impact decay, price stabilization off
  the shock low, and post-peak volume cooling (MDPI Liquidity Recovery, 2026).
- ``residual_stress``: Lagged volatility-scaled shock z-score, abnormal impact
  stress vs. pre-window baseline, and pre-shock drawdown (Ting Liu, Risks Jun 2026).
"""

from __future__ import annotations

from math import isfinite, sqrt
from statistics import fmean
from typing import Callable

from .harness import TradeSpec
from .spot_config import SpotExecutionConfig
from .strategies import tape_features
from .world import PublicRow


FeatureExtractor = Callable[[tuple[PublicRow, ...], SpotExecutionConfig], dict[str, float]]


def _safe(value: float) -> float:
    return float(value) if isfinite(value) else 0.0


def _window_slices(tape: tuple[PublicRow, ...], cfg: SpotExecutionConfig):
    w = cfg.trigger_window
    if len(tape) <= w:
        raise ValueError("tape must have more rows than trigger_window")
    window_start = len(tape) - w
    recent = tape[window_start:]
    pre_start = max(1, window_start - cfg.volatility_lookback)
    pre_rows = tape[pre_start:window_start]
    pre_returns = [
        tape[i].mark / tape[i - 1].mark - 1.0
        for i in range(pre_start, window_start)
    ]
    window_returns = [
        tape[i].mark / tape[i - 1].mark - 1.0
        for i in range(window_start, len(tape))
    ]
    return recent, pre_rows, window_returns, pre_returns, window_start


def extract_core_tape(tape: tuple[PublicRow, ...], cfg: SpotExecutionConfig) -> dict[str, float]:
    """Existing 13 causal public-tape features."""
    spec = TradeSpec(
        trigger_window=cfg.trigger_window,
        trigger_return=cfg.trigger_return,
        decision_delay=cfg.decision_delay,
        horizon=cfg.horizon,
        size=cfg.max_size,
        fee_bps=cfg.fee_bps,
        unwind_slack=cfg.unwind_slack,
    )
    raw = tape_features(tape, spec)
    return {k: _safe(v) for k, v in raw.items()}


def extract_illusion_of_liquidity(
    tape: tuple[PublicRow, ...], cfg: SpotExecutionConfig
) -> dict[str, float]:
    """Net-vs-gross volume persistence and net-flow impact (HBS Apr 2026)."""
    recent, pre_rows, _w_ret, _p_ret, _ws = _window_slices(tape, cfg)
    gross_recent = sum(r.volume for r in recent)
    net_recent = abs(sum(r.signed_volume for r in recent))
    net_to_gross = net_recent / gross_recent if gross_recent > 1e-12 else 0.0

    if pre_rows:
        pre_gross = sum(r.volume for r in pre_rows)
        pre_net_per_tick = fmean(abs(r.signed_volume) for r in pre_rows)
        pre_net_to_gross = (
            abs(sum(r.signed_volume for r in pre_rows)) / pre_gross
            if pre_gross > 1e-12
            else 0.0
        )
    else:
        pre_net_per_tick = 0.0
        pre_net_to_gross = 0.0

    mean_recent_abs_net = fmean(abs(r.signed_volume) for r in recent)
    net_volume_surge = (
        mean_recent_abs_net / pre_net_per_tick if pre_net_per_tick > 1e-12 else 0.0
    )
    drop_abs = abs(tape[-1].mark / tape[-1 - cfg.trigger_window].mark - 1.0)
    # Return magnitude per unit of directional net flow (HBS 2026 impact proxy).
    vol_per_net_flow = drop_abs / max(1e-6, net_recent)
    churn_ratio = (gross_recent - net_recent) / gross_recent if gross_recent > 1e-12 else 0.0
    return {
        "net_to_gross_ratio": _safe(net_to_gross),
        "pre_net_to_gross_ratio": _safe(pre_net_to_gross),
        "net_volume_surge": _safe(net_volume_surge),
        "vol_per_net_flow": _safe(vol_per_net_flow),
        "gross_churn_share": _safe(churn_ratio),
    }


def extract_risk_absorption(
    tape: tuple[PublicRow, ...], cfg: SpotExecutionConfig
) -> dict[str, float]:
    """Residual supply pressure & absorption cost (Ziyao Wang, arXiv:2605.30672)."""
    recent, pre_rows, _w_ret, pre_returns, _ws = _window_slices(tape, cfg)
    pre_mean_vol = fmean(r.volume for r in pre_rows) if pre_rows else 0.0
    cum_sell = -sum(r.signed_volume for r in recent)
    residual_supply_pressure = (
        cum_sell / (len(recent) * pre_mean_vol) if pre_mean_vol > 1e-12 else 0.0
    )
    pre_vol = sqrt(fmean(r * r for r in pre_returns)) if pre_returns else 0.0
    # Wang (2026): expected rebound scales with residual supply * risk-bearing cost.
    absorption_cost_proxy = residual_supply_pressure * pre_vol

    per_tick_sell = [-r.signed_volume for r in recent]
    peak_sell = max(per_tick_sell)
    last_sell = per_tick_sell[-1]
    # Positive when peak forced selling happened earlier and is now tapering off.
    selling_exhaustion = (
        (peak_sell - last_sell) / peak_sell if peak_sell > 1e-12 else 0.0
    )
    # Front-loaded vs. back-loaded selling concentration (fire sale burst vs. grind).
    split = max(1, len(per_tick_sell) // 2)
    early_sell = fmean(per_tick_sell[:split])
    late_sell = fmean(per_tick_sell[split:]) if len(per_tick_sell) > split else last_sell
    sell_burst_decay = (early_sell - late_sell) / max(1e-6, abs(early_sell) + abs(late_sell))
    return {
        "residual_supply_pressure": _safe(residual_supply_pressure),
        "absorption_cost_proxy": _safe(absorption_cost_proxy),
        "selling_exhaustion": _safe(selling_exhaustion),
        "sell_burst_decay": _safe(sell_burst_decay),
    }


def extract_liquidity_recovery(
    tape: tuple[PublicRow, ...], cfg: SpotExecutionConfig
) -> dict[str, float]:
    """Post-shock impact decay & price stabilization (MDPI Liquidity Recovery 2026)."""
    recent, _pre_rows, window_returns, _pre_returns, _ws = _window_slices(tape, cfg)
    split = max(1, len(recent) // 2)
    early_rows, late_rows = recent[:split], recent[split:]
    early_ret = sum(window_returns[:split])
    late_ret = sum(window_returns[split:]) if len(window_returns) > split else window_returns[-1]
    early_vol = sum(r.volume for r in early_rows)
    late_vol = sum(r.volume for r in late_rows) if late_rows else recent[-1].volume

    early_impact = abs(early_ret) / max(1e-6, early_vol)
    late_impact = abs(late_ret) / max(1e-6, late_vol)
    # < 1 means price impact per unit volume is healing/normalizing; > 1 means worsening.
    impact_recovery_ratio = (
        late_impact / early_impact if early_impact > 1e-12 else 1.0
    )

    marks = [r.mark for r in recent]
    low_mark, high_mark = min(marks), max(marks)
    span = high_mark - low_mark
    # 0 = sitting at the window low (still falling); 1 = fully stabilized back to high.
    price_stabilization = (marks[-1] - low_mark) / span if span > 1e-12 else 0.5

    peak_vol = max(r.volume for r in recent)
    volume_cooling = (peak_vol - recent[-1].volume) / peak_vol if peak_vol > 1e-12 else 0.0
    # Did buyers step in on the final tick (positive signed flow after selling)?
    final_buy_step_in = (
        recent[-1].signed_volume / recent[-1].volume if recent[-1].volume > 1e-12 else 0.0
    )
    return {
        "impact_recovery_ratio": _safe(impact_recovery_ratio),
        "price_stabilization": _safe(price_stabilization),
        "volume_cooling": _safe(volume_cooling),
        "final_buy_step_in": _safe(final_buy_step_in),
    }


def extract_residual_stress(
    tape: tuple[PublicRow, ...], cfg: SpotExecutionConfig
) -> dict[str, float]:
    """Lagged stress regime & abnormal impact dislocation (Ting Liu, Risks Jun 2026)."""
    recent, pre_rows, _w_ret, pre_returns, window_start = _window_slices(tape, cfg)
    drop = tape[-1].mark / tape[-1 - cfg.trigger_window].mark - 1.0
    pre_vol = sqrt(fmean(r * r for r in pre_returns)) if pre_returns else 0.0
    expected_window_vol = pre_vol * sqrt(cfg.trigger_window)
    shock_volatility_zscore = (
        drop / expected_window_vol if expected_window_vol > 1e-12 else 0.0
    )

    # Compare shock impact against pre-window average absolute return per unit volume.
    if pre_rows and len(pre_returns) == len(pre_rows):
        pre_impacts = [
            abs(ret) / max(1e-6, row.volume)
            for ret, row in zip(pre_returns, pre_rows)
            if row.volume > 1e-9
        ]
        base_impact = fmean(pre_impacts) if pre_impacts else 0.0
    else:
        base_impact = 0.0
    shock_vol_sum = sum(r.volume for r in recent)
    shock_impact = abs(drop) / max(1e-6, shock_vol_sum)
    abnormal_impact_stress = (
        shock_impact / base_impact if base_impact > 1e-12 else 0.0
    )

    # Pre-shock drawdown strictly BEFORE the trigger window (already weak vs. calm).
    pre_marks = [r.mark for r in tape[max(0, window_start - cfg.volatility_lookback):window_start]]
    if pre_marks:
        peak_before = max(pre_marks)
        pre_drawdown_stress = (
            pre_marks[-1] / peak_before - 1.0 if peak_before > 1e-12 else 0.0
        )
    else:
        pre_drawdown_stress = 0.0

    return {
        "shock_volatility_zscore": _safe(shock_volatility_zscore),
        "abnormal_impact_stress": _safe(abnormal_impact_stress),
        "pre_drawdown_stress": _safe(pre_drawdown_stress),
    }


FEATURE_REGISTRY: dict[str, FeatureExtractor] = {
    "core_tape": extract_core_tape,
    "illusion_of_liquidity": extract_illusion_of_liquidity,
    "risk_absorption": extract_risk_absorption,
    "liquidity_recovery": extract_liquidity_recovery,
    "residual_stress": extract_residual_stress,
}


def extract_spot_features(
    tape: tuple[PublicRow, ...],
    cfg: SpotExecutionConfig,
    groups: tuple[str, ...] | None = None,
) -> dict[str, float]:
    """Compute strictly causal features across the requested registered groups."""
    selected = groups if groups is not None else tuple(FEATURE_REGISTRY)
    unknown = [g for g in selected if g not in FEATURE_REGISTRY]
    if unknown:
        raise ValueError(f"unknown feature groups: {unknown}")
    out: dict[str, float] = {}
    for group in selected:
        out.update(FEATURE_REGISTRY[group](tape, cfg))
    return out
