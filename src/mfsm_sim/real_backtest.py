"""Long-only spot portfolio backtester with explicit L1 turnover costs.

Follows the long-only cash-simplex accounting of arXiv:2611.14699v1 (Nov 2026):
  - Weights w_t live on the unit simplex: w_i >= 0, sum(w_t) == 1.0 (cash is an explicit asset).
  - Idealized close fills earn day t+1's return. For a signal requiring the final
    close, use next-open execution in the reality engine to model the delay.
  - Portfolio weights drift naturally between rebalances; transaction cost c * ||w_t - w_drifted||_1
    is charged on every dollar of actual turnover.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from math import sqrt
import numpy as np

from .real_data import SpotMarketPanel


@dataclass(frozen=True)
class BacktestResult:
    name: str
    dates: tuple[str, ...]
    equity: np.ndarray          # Wealth curve starting at 1.0
    daily_returns: np.ndarray   # Net daily returns after transaction costs
    weights: np.ndarray         # Target weights (T, N_assets_plus_cash)
    turnover: np.ndarray        # L1 change across both legs, including cash (0..2)
    cash_weight: np.ndarray     # Fraction parked in cash / safe reserve each day
    metrics: dict


def _validate_spot_inputs(
    name: str, panel: SpotMarketPanel, weights: np.ndarray, cash_col_index: int | None,
) -> None:
    days, assets = len(panel.dates), len(panel.symbols)
    if not days or any(a >= b for a, b in zip(panel.dates, panel.dates[1:])):
        raise ValueError(f"{name}: dates must be nonempty and strictly increasing")
    if weights.shape not in ((days, assets), (days, assets + 1)):
        raise ValueError(f"{name}: weights must match panel days and assets plus optional cash")
    if cash_col_index is not None and not 0 <= cash_col_index < weights.shape[1]:
        raise ValueError(f"{name}: cash column out of range")
    if not np.isfinite(weights).all():
        raise ValueError(f"{name}: non-finite weights")
    if np.any(weights < -1e-9):
        raise ValueError(f"{name}: negative weight detected (shorting is forbidden)")
    if np.any(np.abs(weights.sum(axis=1) - 1.0) > 1e-5):
        raise ValueError(f"{name}: weights must sum to 1.0 on every day")


def _after_cost_return(gross: float, cost: float) -> float:
    """Fees leave the account at execution, before returns accrue."""
    if not 0 <= cost < 1:
        raise ValueError("trading costs must be nonnegative and leave positive capital")
    return gross - cost * (1.0 + gross)


def compute_metrics(
    dates: tuple[str, ...],
    daily_returns: np.ndarray,
    turnover: np.ndarray,
    cash_weight: np.ndarray,
    trading_days_per_year: int = 252,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict:
    """Compute investor-grade performance & crash-survival metrics over an optional date slice."""
    idx = [
        i for i, d in enumerate(dates)
        if (start_date is None or d >= start_date) and (end_date is None or d <= end_date)
    ]
    if not idx:
        return {"days": 0}
    r = daily_returns[idx]
    to = turnover[idx]
    cw = cash_weight[idx]
    sub_dates = [dates[i] for i in idx]

    equity = np.cumprod(1.0 + r)
    total_return = float(equity[-1] - 1.0)
    years = len(r) / float(trading_days_per_year)
    cagr = float(equity[-1] ** (1.0 / years) - 1.0) if years > 0 and equity[-1] > 0 else -1.0

    peaks = np.maximum.accumulate(np.concatenate(([1.0], equity)))[1:]
    drawdowns = equity / peaks - 1.0
    max_dd = float(np.min(drawdowns))
    worst_dd_idx = int(np.argmin(drawdowns))

    ann_vol = float(np.std(r, ddof=1) * sqrt(trading_days_per_year)) if len(r) > 1 else 0.0
    sharpe = float((np.mean(r) * trading_days_per_year) / ann_vol) if ann_vol > 1e-12 else 0.0
    downside = r[r < 0.0]
    down_vol = float(np.sqrt(np.mean(downside ** 2)) * sqrt(trading_days_per_year)) if len(downside) else 0.0
    sortino = float((np.mean(r) * trading_days_per_year) / down_vol) if down_vol > 1e-12 else 0.0
    calmar = float(cagr / abs(max_dd)) if max_dd < -1e-9 else None

    # Calendar-year returns to inspect crash years (e.g., 2022, 2025, 2026).
    by_year: dict[str, list[float]] = {}
    for d, ret in zip(sub_dates, r):
        by_year.setdefault(d[:4], []).append(float(ret))
    annual_returns = {
        yr: float(np.prod([1.0 + x for x in vals]) - 1.0)
        for yr, vals in sorted(by_year.items())
    }
    worst_year = min(annual_returns.items(), key=lambda kv: kv[1]) if annual_returns else None

    # Worst 5% of rolling 21-day returns (monthly crash pain).
    if len(r) >= 21:
        # Keep the window containing bankruptcy, omit windows starting with no capital.
        starts = np.concatenate(([1.0], equity[:-21]))
        live = starts > 0
        rolling_21 = equity[20:][live] / starts[live] - 1.0
        sorted_m = np.sort(rolling_21)
        cvar_monthly_5pct = float(np.mean(sorted_m[:max(1, len(sorted_m) // 20)]))
    else:
        cvar_monthly_5pct = float(total_return)

    return {
        "start_date": sub_dates[0],
        "end_date": sub_dates[-1],
        "days": len(r),
        "total_return": total_return,
        "cagr": cagr,
        "ann_vol": ann_vol,
        "sharpe": sharpe,
        "sortino": sortino,
        "max_drawdown": max_dd,
        "max_drawdown_date": sub_dates[worst_dd_idx],
        "calmar": calmar,
        "cvar_21d_5pct": cvar_monthly_5pct,
        "ann_turnover": float(np.mean(to) * trading_days_per_year),
        "avg_cash_weight": float(np.mean(cw)),
        "worst_calendar_year": {"year": worst_year[0], "return": worst_year[1]} if worst_year else None,
        "annual_returns": annual_returns,
    }


def run_simplex_backtest(
    name: str,
    panel: SpotMarketPanel,
    target_weights: np.ndarray,
    *,
    cost_bps: float = 10.0,
    cash_col_index: int | None = None,
    trading_days_per_year: int = 252,
    oos_split_date: str = "2022-01-01",
    eval_start_date: str = "2016-01-01",
) -> BacktestResult:
    """Execute long-only spot weights with strict 1-day signal lag and drifted l1 costs.

    ``target_weights[t]`` is decided using information available ONLY up to close of day ``t``,
    rebalanced at close of day ``t``, and earns day ``t+1``'s asset returns.
    If ``target_weights`` has shape ``(T, N + 1)``, the final column is pure 0%-yield spot cash
    (used when no cash ETF like SHY exists, e.g., USDT in spot crypto).
    """
    _validate_spot_inputs(name, panel, target_weights, cash_col_index)
    if not np.isfinite(cost_bps) or cost_bps < 0:
        raise ValueError("cost_bps must be finite and nonnegative")
    rets = panel.returns()
    t_len, n_assets = rets.shape
    extra_cash = target_weights.shape[1] == n_assets + 1
    asset_rets = np.column_stack((rets, np.zeros(t_len))) if extra_cash else rets

    cost_rate = cost_bps / 10_000.0
    net_rets = np.zeros(t_len, dtype=float)
    turnover = np.zeros(t_len, dtype=float)
    cash_w = np.zeros(t_len, dtype=float)

    # Start in 100% cash until first active rebalance date.
    cash_idx = (asset_rets.shape[1] - 1) if extra_cash else cash_col_index
    current_w = np.zeros(asset_rets.shape[1], dtype=float)
    if cash_idx is not None:
        current_w[cash_idx] = 1.0
        cash_w[0] = 1.0
    else:
        current_w = target_weights[0].copy()

    for t in range(t_len - 1):
        # Rebalance at close of day t to target_weights[t]
        desired = target_weights[t]
        l1_diff = float(np.sum(np.abs(desired - current_w)))
        tc = cost_rate * l1_diff
        turnover[t + 1] = l1_diff
        if cash_idx is not None:
            cash_w[t + 1] = float(desired[cash_idx])

        # Day t+1 gross return earned by weights held overnight into t+1
        gross = float(np.dot(desired, asset_rets[t + 1]))
        net_rets[t + 1] = _after_cost_return(gross, tc)

        # Drift weights organically after day t+1 returns
        grown = desired * (1.0 + asset_rets[t + 1])
        denom = float(np.sum(grown))
        if denom > 1e-12:
            current_w = grown / denom
        else:
            current_w = desired.copy()

    # The split belongs only to evaluation, including when it falls on a trading day.
    start = bisect_left(panel.dates, eval_start_date)
    split = bisect_left(panel.dates, oos_split_date, lo=start)

    def metrics_for(rows: slice) -> dict:
        return compute_metrics(
            panel.dates[rows], net_rets[rows], turnover[rows], cash_w[rows],
            trading_days_per_year=trading_days_per_year,
        )

    equity = np.cumprod(1.0 + net_rets)
    return BacktestResult(
        name=name,
        dates=panel.dates,
        equity=equity,
        daily_returns=net_rets,
        weights=target_weights,
        turnover=turnover,
        cash_weight=cash_w,
        metrics={
            "full": metrics_for(slice(start, None)),
            "in_sample": metrics_for(slice(start, split)),
            "out_of_sample": metrics_for(slice(split, None)),
        },
    )
