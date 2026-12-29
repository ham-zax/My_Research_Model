"""Frozen spot crypto research candidates. Inputs must be available as of each close."""
from dataclasses import dataclass
from datetime import date, timedelta
import json

import numpy as np

from .crypto_cycle_and_pairs import CryptoCycleConfig, cycle_eligibility, strategy_crypto_low_turnover_cycle
from .real_data import SpotMarketPanel
from .reality_engine import FrictionConfig
from .spot_audit import audit_trials
from .spot_replay import ExitLimits, SpotLedger, SpotUniverse, build_spot_universe, run_spot_replay


@dataclass(frozen=True)
class FlowInputs:
    """Point-in-time radar, never an execution venue.

    Funding is the day's summed fractional rate. Open interest is in base units.
    Unlock fraction is announced supply due within seven days divided by circulating
    supply, from announcements public by that close. Do not backfill later revisions.
    """
    dates: tuple[str, ...]
    symbols: tuple[str, ...]
    daily_funding: np.ndarray
    open_interest: np.ndarray
    unlock_fraction: np.ndarray


def _with_cash(risk: np.ndarray) -> np.ndarray:
    return np.column_stack((risk, np.maximum(0., 1. - risk.sum(axis=1))))


def staged_targets(panel: SpotMarketPanel) -> np.ndarray:
    """Daily challenger with three equal slots and a 10/50/100% entry ladder.

    Keep qualified winners in their slots. Reduce a stretched position only after
    reversal, and keep it reduced until stretch cools. The execution layer may
    further lower positions to respect liquidity and available capital.
    """
    cfg = CryptoCycleConfig()
    eligible = cycle_eligibility(panel, cfg)
    btc = panel.idx("BTCUSDT")
    c = panel.close
    risk = np.zeros_like(c, dtype=float)
    held = np.zeros(panel.n_assets, dtype=bool)
    streak = np.zeros(panel.n_assets, dtype=int)
    trimmed = held.copy()
    recovery = 7
    for t in range(cfg.btc_canary_sma, panel.n_days):
        avg = c[t-cfg.trend_sma_days+1:t+1].mean(axis=0)
        momentum = c[t] / c[t-cfg.mom_lookback] - 1.
        weak = (c[t, btc] < c[t-cfg.btc_canary_sma+1:t+1, btc].mean()
                and c[t, btc] / c[t-60, btc] - 1. < -.05)
        recovery = 0 if weak else recovery + 1
        confirmed = eligible[t] & (c[t] > avg) & (momentum > 0)
        held &= eligible[t] & (c[t] >= cfg.fast_exit_sma_mult * avg) & (momentum > 0)
        if not weak:
            candidates = np.flatnonzero(confirmed & ~held)
            ranked = candidates[np.argsort(-momentum[candidates], kind="stable")]
            held[ranked[:cfg.top_n - held.sum()]] = True

        streak = np.where(held & confirmed, streak + 1, 0)
        fraction = np.where(streak >= 7, 1., np.where(streak >= 3, .5, .1))
        stretch = c[t] / avg - 1.
        peak = c[t-13:t+1].max(axis=0)
        trimmed |= ((stretch >= cfg.euphoria_stretch_climax)
                    & (1 - c[t] / peak >= cfg.euphoria_peak_pullback))
        trimmed &= held & (stretch > cfg.euphoria_cool_below)
        fraction[trimmed] *= cfg.euphoria_keep_frac
        risk[t] = held * fraction / cfg.top_n
        # Rebuild exposure in steps after a warning, without forcing purchases.
        ceiling = cfg.btc_winter_cap if recovery < 3 else (.5 if recovery < 7 else 1.)
        total = risk[t].sum()
        if total > ceiling:
            risk[t] *= ceiling / total
    return _with_cash(risk)


def flow_limits(panel: SpotMarketPanel, feed: FlowInputs) -> dict[str, np.ndarray]:
    """Separate exposure multipliers in [0,1]. No flow signal can initiate a trade."""
    c, v, buy = panel.close, panel.volume, panel.taker_buy_volume
    if feed.dates != panel.dates or feed.symbols != panel.symbols or buy is None:
        raise ValueError("aligned radar and observed spot taker buys are required")
    observed = panel.observed if panel.observed is not None else np.ones(c.shape, bool)
    for a in (buy, feed.daily_funding, feed.open_interest, feed.unlock_fraction):
        if a.shape != c.shape or not np.isfinite(a[observed]).all():
            raise ValueError("missing or misaligned radar values")
    if (np.any((buy < 0) | (buy > v)) or np.any(feed.open_interest < 0)
            or np.any(feed.unlock_fraction < 0)):
        raise ValueError("invalid market flow inputs")
    gates = {key: np.ones(c.shape) for key in
             ("spot_demand", "recovery", "breadth", "leadership", "supply")}
    valid = cycle_eligibility(panel, CryptoCycleConfig())
    btc = panel.idx("BTCUSDT")
    oi = feed.open_interest
    for t in range(20, len(c)):
        live = valid[t]
        if not live.any():
            continue
        # Distinguish actual taker demand from a leverage-led advance.
        window = slice(t-2, t+1)
        spot_bid = buy[window].sum(axis=0) > .5 * v[window].sum(axis=0)
        crowded = ((oi[t] > 1.10 * oi[t-3])
                   & (feed.daily_funding[window].sum(axis=0) > .0015))
        gates["spot_demand"][t, ~spot_bid | crowded] = .5
        # Require volume and buyer recovery after a sharp drawdown.
        dip = c[t] < .90 * c[t-6:t].max(axis=0)
        restored = ((v[t] >= np.median(v[t-20:t], axis=0)) & (buy[t] > .5*v[t])
                    & (c[t] > c[t-1]))
        gates["recovery"][t, dip & ~restored] = 0.
        # Count only seasoned assets, including assets that die later.
        if np.mean(c[t, live] > c[t-20, live]) < .5:
            gates["breadth"][t] = .5
        # After BTC leads a five-day rally, require laggards to start catching up.
        lead = c[t-1] / c[t-6] - 1.
        lagging = (lead[btc] > .03) & (lead < lead[btc]) & (c[t] <= c[t-1])
        gates["leadership"][t, lagging] = .5
        gates["supply"][t, feed.unlock_fraction[t] >= .02] = 0.
    return gates


def _rules(panel: SpotMarketPanel, feed: FlowInputs):
    """The cycle is the control. Each individual gate alters only the staged book."""
    cycle, _ = strategy_crypto_low_turnover_cycle(panel, feed.daily_funding)
    staged = staged_targets(panel)
    gates = flow_limits(panel, feed)
    trials = {"cycle": cycle, "exit_sized": cycle, "staged": staged}
    for name, multiplier in gates.items():
        trials[name] = _with_cash(staged[:, :-1] * multiplier)
    # A common warning shared by several indicators should not multiply penalties.
    trials["combined"] = _with_cash(staged[:, :-1] * np.minimum.reduce(list(gates.values())))

    btc = panel.idx("BTCUSDT")
    hold = np.zeros_like(panel.close, dtype=float)
    hold[:, btc] = 1.
    trend = np.zeros_like(hold)
    prices = panel.close[:, btc]
    avg = np.lib.stride_tricks.sliding_window_view(prices, 100).mean(axis=1)
    trend[99:, btc] = .5 * (prices[99:] > avg)
    return trials, {"hold_btc": _with_cash(hold), "half_btc_trend": _with_cash(trend),
                    "cash": _with_cash(np.zeros_like(hold))}


def _score(book: SpotLedger, stress: SpotLedger, start: int) -> dict:
    r = book.daily_returns[start:]
    curve = np.r_[1., np.cumprod(1 + r)]
    peaks = np.maximum.accumulate(curve)
    days = np.arange(len(curve))
    since_peak = days - np.maximum.accumulate(np.where(curve >= peaks, days, 0))
    if stress.stale_value[[start-1, -1]].any() or stress.equity[start-1] <= 0:
        raise ValueError("invalid valuation in double-cost test")
    return {
        "return": float(curve[-1] - 1),
        "drawdown": float(np.min(curve / peaks) - 1),
        "days_underwater": int(since_peak.max()),
        "double_cost_return": float(np.prod(1 + stress.daily_returns[start:]) - 1),
        **book.execution_summary(start),
    }


def compare_crypto(universe: SpotUniverse, feed: FlowInputs, *, open_depth=None) -> dict:
    """Frozen comparison v1. The first half supplies history, then two disjoint quarters.

    No fitting, parameter search or selection on the final quarter. All replays
    carry actual positions across boundaries. The stressed run never reselects.
    """
    p = universe.panel
    n = p.n_days
    a, b = n // 2, 3 * n // 4
    if n < 480 or not universe.observed[:, p.idx("BTCUSDT")].all():
        raise ValueError("require at least 480 days with a continuous Bitcoin reference")
    first = date.fromisoformat(p.dates[0])
    if any(day != (first + timedelta(days=i)).isoformat() for i, day in enumerate(p.dates)):
        raise ValueError("use a daily UTC calendar with explicit missing observations")
    if p.observed is None or not np.array_equal(p.observed, universe.observed):
        raise ValueError("inconsistent listing history")
    trials, references = _rules(p, feed)
    books, scores = {}, {}
    for name, target in (trials | references).items():
        limits = ExitLimits() if name in trials and name != "cycle" else None
        base, stress = [
            run_spot_replay(
                universe, target, initial_cash=10_000., participation=.01, delay=2,
                open_depth=open_depth, exit_limits=limits,
                friction=FrictionConfig(base_fee_bps=25*scale, base_spread_bps=10*scale,
                                        panic_slippage_mult=0.),
            ) for scale in (1, 2)
        ]
        books[name] = base
        scores[name] = _score(base, stress, b)
    candidates = {name: books[name] for name in trials}
    audits = {
        name: audit_trials(candidates, books[name], calibration_start=p.dates[a],
                           evaluation_start=p.dates[b], block_days=14, draws=999, seed=0)
        for name in references
    }
    summary = audits["cash"]
    return {
        "protocol": "crypto-spot-v1", "counts": summary["counts"],
        "calibration_start": p.dates[a], "evaluation_start": p.dates[b],
        "selected": summary["selected"], "calibration_returns": summary["calibration_returns"],
        "candidates": {name: scores[name] for name in candidates},
        "benchmarks": {name: {**scores[name], "audit": audits[name]} for name in references},
    }


def synthetic_market() -> tuple[SpotUniverse, FlowInputs]:
    """Artificial waves, a late listing, market stress and known-as-of supply warnings."""
    n = 480
    dates = tuple(str(date(2020, 1, 1) + timedelta(days=i)) for i in range(n))
    t = np.arange(n)
    prices = np.column_stack([10*np.exp(.002*t + .18*np.sin(t/18 + j))
                              for j in range(5)])
    prices[372:405, 0] *= .65
    prices[390:, 2] *= .5
    volume = 2.e6 * (1.2 + np.cos(t/7))
    volume[380:410] *= .002
    series = {}
    for j, symbol in enumerate(("BTCUSDT", "A", "B", "C", "NEW")):
        series[symbol] = [
            dict(date=d, open=p, high=p, low=p, close=p, volume=v,
                 taker_buy_volume=v*(.52 + .12*np.sin(i/9+j)))
            for i, (d, p, v) in enumerate(zip(dates, prices[:, j], volume))
            if j != 4 or i >= 220
        ]
    u = build_spot_universe(dates, series)
    funding = np.zeros_like(prices)
    funding[332:350, 2] = .002
    interest = np.full_like(prices, 100.)
    interest[335:350, 2] = 130.
    unlocks = np.zeros_like(prices)
    unlocks[383:390, 2] = .08
    return u, FlowInputs(dates, u.panel.symbols, funding, interest, unlocks)


if __name__ == "__main__":
    print(json.dumps(compare_crypto(*synthetic_market()), indent=2, allow_nan=False))
