"""Cash-funded replay of spot bars and total-return fund units. No market-data access."""
from dataclasses import dataclass, replace
from collections.abc import Callable

import numpy as np

from .real_backtest import _validate_spot_inputs, compute_metrics
from .real_data import SpotMarketPanel
from .reality_engine import FrictionConfig, trailing_cost_bps


@dataclass(frozen=True)
class SpotUniverse:
    panel: SpotMarketPanel
    observed: np.ndarray  # A quote exists. Missing quotes are mark-only, never fills.
    settlement: np.ndarray  # Cash per unit at terminal open, NaN on ordinary days.


def fund_universe(panel: SpotMarketPanel) -> SpotUniverse:
    """Express raw fund bars as reinvested units, anchored to first-day prices.

    Adjust prices and share volume inversely. The ledger then earns the total
    return without treating distributions as losses or fabricating liquidity.
    """
    panel.returns()
    for field in ("open", "raw_close", "high", "low", "volume"):
        a = getattr(panel, field)
        if a.shape != panel.close.shape or not np.isfinite(a).all() or np.any(a < 0):
            raise ValueError(f"invalid fund {field}")
    if np.any(panel.raw_close == 0) or np.any(panel.open == 0):
        raise ValueError("fund quotes must be positive")
    basis = panel.close / panel.raw_close
    factor = basis / basis[0]
    close = panel.raw_close * factor
    observed = panel.observed if panel.observed is not None else np.ones(close.shape, bool)
    units = replace(panel, open=panel.open * factor, high=panel.high * factor,
                    low=panel.low * factor, close=close, raw_close=close,
                    volume=panel.volume / factor, observed=observed)
    return SpotUniverse(units, observed, np.full(close.shape, np.nan))


def build_spot_universe(
    dates: tuple[str, ...], series: dict[str, list[dict]], *,
    settlements: dict[str, tuple[str, float]] | None = None,
) -> SpotUniverse:
    """Align listing histories to an explicit calendar without a survivors filter.

    Use separate symbols for relistings. A terminal event must be supplied explicitly,
    including zero recovery for bankruptcy. Never infer a sale from the final bar.
    """
    if not series or not dates or any(a >= b for a, b in zip(dates, dates[1:])):
        raise ValueError("supply symbols and strictly increasing dates")
    events = settlements or {}
    if events.keys() - series.keys():
        raise ValueError("unknown settlement symbol")
    index = {day: i for i, day in enumerate(dates)}
    shape = (len(dates), len(series))
    observed = np.zeros(shape, dtype=bool)
    taker = np.full(shape, np.nan)
    settlement = np.full(shape, np.nan)
    o, h, l, c, volume = np.zeros((5, *shape))
    for j, (symbol, rows) in enumerate(series.items()):
        end = len(dates)
        if symbol in events:
            day, payout = events[symbol]
            if day not in index or not np.isfinite(payout) or payout < 0:
                raise ValueError("invalid settlement")
            end = index[day]
            settlement[end, j] = payout
        for row in rows:
            i = index.get(row["date"])
            if i is None or i >= end or observed[i, j]:
                raise ValueError(f"{symbol}: duplicate, off-calendar or post-settlement quote")
            values = [float(row[key]) for key in ("open", "high", "low", "close", "volume")]
            a, b, low, close, v = values
            if not (np.isfinite(values).all() and v >= 0 and
                    0 < low <= min(a, close) <= max(a, close) <= b):
                raise ValueError(f"{symbol}: invalid spot bar")
            o[i, j], h[i, j], l[i, j], c[i, j], volume[i, j] = values
            if "taker_buy_volume" in row:
                taker[i, j] = float(row["taker_buy_volume"])
                if not 0 <= taker[i, j] <= v:
                    raise ValueError("taker buy volume outside total spot volume")
            observed[i, j] = True
        # Prelisting placeholders are never eligible. Gaps retain the last mark.
        mark = 1.
        for i in range(len(dates)):
            if observed[i, j]:
                mark = c[i, j]
            else:
                o[i, j] = h[i, j] = l[i, j] = c[i, j] = mark
    if np.isfinite(taker).any():
        if not np.isfinite(taker[observed]).all():
            raise ValueError("incomplete spot taker volume")
        taker[~observed] = 0.
    else:
        taker = None
    panel = SpotMarketPanel("spot", tuple(series), dates, c, c.copy(), o, h, l, volume,
                            taker_buy_volume=taker, observed=observed)
    return SpotUniverse(panel, observed, settlement)


@dataclass(frozen=True)
class SpotLedger:
    dates: tuple[str, ...]
    initial_cash: float
    requested: np.ndarray  # signed units at the scheduled open
    fills: np.ndarray
    fees: np.ndarray       # per-asset commission plus spread, in cash
    units: np.ndarray      # end-of-day balances
    cash: np.ndarray
    equity: np.ndarray     # absolute cash value
    stale_value: np.ndarray
    daily_returns: np.ndarray
    metrics: dict

    def execution_summary(self, start: int = 0) -> dict:
        """Count materially unfilled orders, including buys clipped to fund fees."""
        requested, filled = self.requested[start:], self.fills[start:]
        missing = ~np.isclose(requested, filled, rtol=1e-10, atol=0)
        return {
            "costs": float(self.fees[start:].sum()),
            "failed_exits": int(np.sum(missing & (requested < 0) & (filled == 0))),
            "partial_fills": int(np.sum(missing & (filled != 0))),
        }


def reconcile(universe: SpotUniverse, book: SpotLedger) -> None:
    """Rebuild each balance from receipts independently of the execution loop."""
    panel = universe.panel
    terminal = np.isfinite(universe.settlement)
    before = np.vstack((np.zeros(panel.n_assets), book.units[:-1]))
    retired = np.where(terminal, before, 0.)
    payout = (retired * np.nan_to_num(universe.settlement)).sum(axis=1)
    trade_debits = (book.fills * panel.open + book.fees).sum(axis=1)
    cash = book.initial_cash + np.cumsum(payout - trade_debits)
    units = np.cumsum(book.fills - retired, axis=0)
    equity = cash + (units * panel.close).sum(axis=1)
    # Cash can be zero in a large account, so scale rounding error to the account.
    rounding = max(1e-9, 1e-13 * float(np.max(book.equity)))
    for label, actual, expected in (
        ("cash", book.cash, cash), ("units", book.units, units), ("equity", book.equity, equity),
        ("compounded wealth", book.equity, book.initial_cash * np.cumprod(1 + book.daily_returns)),
    ):
        if (not np.isfinite(actual).all() or np.any(actual < 0)
                or not np.allclose(actual, expected, rtol=1e-10, atol=1e-9 if label == "units" else rounding)):
            raise ValueError(f"unreconciled {label}")
    if (np.any(book.fees < 0) or np.any(book.fills[~universe.observed] != 0)
            or np.any(book.fills * book.requested < 0)
            or np.any(abs(book.fills) > abs(book.requested) + 1e-12)):
        raise ValueError("invalid execution receipt")


@dataclass(frozen=True)
class ExitLimits:
    """Target one day's exit capacity after a volume shock, with a portfolio cash reserve."""
    window: int = 20
    surviving_volume: float = .10
    max_invested: float = .80

    def unit_limits(self, volume: np.ndarray, participation: float) -> np.ndarray:
        if not (0 < self.surviving_volume <= 1 and 0 <= self.max_invested <= 1
                and isinstance(self.window, int) and self.window > 0):
            raise ValueError("invalid stress limits")
        result = np.zeros_like(volume, dtype=float)
        if self.window <= len(volume):
            windows = np.lib.stride_tricks.sliding_window_view(volume, self.window, axis=0)
            normal = np.median(windows, axis=-1)
            result[self.window-1:] = np.minimum(volume[self.window-1:], normal)
        return result * participation * self.surviving_volume


def run_spot_replay(
    universe: SpotUniverse, targets: np.ndarray, *, initial_cash: float,
    participation: float, delay: int = 1, open_depth: np.ndarray | None = None,
    friction: FrictionConfig = FrictionConfig(),
    exit_limits: ExitLimits | None = None,
    trading_days_per_year: int = 365,
    retry_schedule: np.ndarray | None = None,
    trim_band: tuple[float, float] | None = None,
    decision: Callable[[int, np.ndarray, float], np.ndarray | None] | None = None,
) -> SpotLedger:
    """Fill close targets at a later open. By default unfilled amounts expire.

    For one asset, retry_schedule marks decision closes. Revisit a capacity-
    limited target at subsequent opens until filled or superseded. Fees alone
    do not trigger retries. Missing signal quotes cannot issue new orders.
    Optional (trigger, destination) trims use settled closing balances at the
    signal date. They can only sell, and scheduled orders take precedence.
    Alternatively decision receives the signal index, closing units and cash.
    Return asset fractions (remainder stays in cash), or None to hold units.

    Targets end with an explicit cash column. Capacity in units is bounded by a
    fraction of the prior bar's volume and optional opening depth (zero = halt).
    Missing quotes freeze inventory. Supply explicit settlements for permanent loss.
    """
    p = universe.panel
    if trading_days_per_year <= 0:
        raise ValueError("trading_days_per_year must be positive")
    _validate_spot_inputs("replay", p, targets, None)
    n, m = p.close.shape
    if decision is not None and retry_schedule is not None:
        raise ValueError("dynamic decisions cannot use a precomputed retry schedule")
    if retry_schedule is not None and (
        retry_schedule.shape != (n,) or retry_schedule.dtype != bool or m != 1
        or exit_limits is not None or np.isfinite(universe.settlement).any()
    ):
        raise ValueError("retry schedule requires one unterminated asset and a boolean calendar")
    if trim_band is not None and (retry_schedule is None or
                                  not 0 <= trim_band[1] < trim_band[0] <= 1):
        raise ValueError("trim band needs a retry schedule and a lower destination")
    pending = None
    trimming = False
    last_order = -1
    if targets.shape[1] != m + 1 or np.any(targets < 0):
        raise ValueError("require nonnegative spot targets plus cash")
    if not np.isfinite(initial_cash) or initial_cash <= 0 or not 0 < participation <= 1:
        raise ValueError("invalid starting cash or participation")
    if not isinstance(delay, int) or delay < 1 or friction.execution_mode != "next_open":
        raise ValueError("require a positive whole number of opens after the signal")
    if open_depth is not None and (open_depth.shape != p.close.shape
                                   or not np.isfinite(open_depth).all() or np.any(open_depth < 0)):
        raise ValueError("opening depth must be aligned, finite and nonnegative")
    returns = p.returns()
    returns[1:][~(universe.observed[1:] & universe.observed[:-1])] = 0.
    rates = trailing_cost_bps(returns, friction) / 10_000
    limits = exit_limits.unit_limits(p.volume, participation) if exit_limits else None
    if np.any(rates >= 1):
        raise ValueError("costs must leave positive proceeds")
    requested, fills, fees, units = np.zeros((4, n, m))
    cash = np.full(n, initial_cash, dtype=float)
    turnover = np.zeros(n)
    for t in range(1, n):
        held = units[t-1].copy()
        terminal = np.isfinite(universe.settlement[t])
        available = cash[t-1] + held[terminal] @ universe.settlement[t, terminal]
        held[terminal] = 0.
        if t < delay:
            units[t], cash[t] = held, available
            continue
        price = p.open[t]
        nav = available + held @ price
        signal = t - delay
        if retry_schedule is not None:
            if retry_schedule[signal] and universe.observed[signal, 0]:
                pending = signal
                trimming = False
            elif (trim_band is not None and pending is None and signal >= last_order
                  and universe.observed[signal, 0]):
                value = units[signal, 0] * p.close[signal, 0]
                if value > trim_band[0] * (value + cash[signal]):
                    pending = signal
                    trimming = True
            if pending is None:
                units[t], cash[t] = held, available
                continue
            signal = pending
            last_order = t
        rate = rates[t-1]
        weight = targets[signal, :-1] * universe.observed[signal]
        if decision is not None:
            proposed = decision(signal, units[signal].copy(), float(cash[signal]))
            if proposed is None:
                units[t], cash[t] = held, available
                continue
            weight = np.asarray(proposed, dtype=float)
            if (weight.shape != (m,) or not np.isfinite(weight).all()
                    or np.any(weight < 0) or weight.sum() > 1 + 1e-12
                    or np.any(weight[~universe.observed[signal]])):
                raise ValueError(f"invalid spot decision at {p.dates[signal]}")
        if trimming:
            weight[0] = min(trim_band[1], held[0] * price[0] / nav) if nav else 0.
        if exit_limits is not None:
            budget = min(float(weight.sum()), exit_limits.max_invested)
            if weight.sum() > budget:
                weight *= budget / weight.sum()
            if nav > 0:
                weight = np.minimum(weight, limits[signal] * price / nav)
                # Selling down to a cap also reduces wealth by the sale fee.
                # Allow for that loss, including the cost of the extra sale.
                sell_value = np.maximum(held * price - weight * nav, 0.)
                retained = held @ price - sell_value.sum()
                excess = retained - budget * (nav - sell_value @ rate)
                if excess > 0 and retained > 0:
                    weight *= max(0., 1 - excess / (retained * (1 - budget * rate.max())))
        change = weight * nav - held * price
        # Suppress floating-point dust on unchanged targets. An exit always
        # submits the exact outstanding units, even for tiny residual holdings.
        change[abs(change) <= 8 * np.finfo(float).eps * nav] = 0.
        requested[t] = np.where(weight == 0, -held, change / price)
        capacity = participation * p.volume[t-1] * universe.observed[t]
        if open_depth is not None:
            capacity = np.minimum(capacity, open_depth[t])
        order = np.clip(requested[t], -capacity, capacity)
        if retry_schedule is not None:
            affordable = available / (price[0] * (1 + rate[0]))
            if abs(min(requested[t, 0], affordable)) <= capacity[0]:
                pending = None
        # Only realized sales can finance buys. Scale buys together to avoid
        # making the result depend on the order of symbols in the panel.
        sells = np.maximum(-order, 0.)
        buys = np.maximum(order, 0.)
        available += sells @ (price * (1 - rate))
        if exit_limits is not None:
            # After actual sales, even blocked holdings consume risk capacity.
            # Enforce invested + purchases <= budget * (wealth - purchase costs).
            invested = (held - sells) @ price
            room = max(0., budget * (available + invested) - invested)
            debit = buys @ (price * (1 + budget * rate))
            if debit > room:
                buys *= room / debit
        needed = buys @ (price * (1 + rate))
        if needed > available:
            buys *= available / needed
        fills[t] = buys - sells
        fees[t] = abs(fills[t]) * price * rate
        units[t] = held + fills[t]
        cash[t] = max(0., available - needed)
        if nav > 0:
            turnover[t] = abs(fills[t]) @ price / nav

    equity = cash + (units * p.close).sum(axis=1)
    daily = np.zeros(n)
    alive = equity[:-1] > 0
    daily[1:][alive] = equity[1:][alive] / equity[:-1][alive] - 1
    reserve = np.divide(cash, equity, out=np.zeros(n), where=equity > 0)
    metrics = compute_metrics(p.dates[1:], daily[1:], turnover[1:], reserve[1:], trading_days_per_year)
    stale = (units * p.close * ~universe.observed).sum(axis=1)
    metrics["stale_end_value"] = float(stale[-1])
    book = SpotLedger(p.dates, initial_cash, requested, fills, fees, units, cash, equity,
                      stale, daily, metrics)
    reconcile(universe, book)
    metrics.update(book.execution_summary())
    return book
