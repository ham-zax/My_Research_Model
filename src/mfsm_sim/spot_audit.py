"""Chronological diagnostics for a declared family of causal spot replays."""
from bisect import bisect_left
from datetime import date, timedelta
import json

import numpy as np

from .real_strategies import strategy_dual_momentum_gtaa
from .spot_replay import SpotLedger, build_spot_universe, run_spot_replay


def _run_diagnostics(book: SpotLedger, start: int) -> dict:
    # An exposure run starts on entry and includes the exit day's P&L. Count
    # partial runs at either evaluation boundary only for their held-out portion.
    invested = (book.units > 0).any(axis=1)
    end = np.flatnonzero(~invested[start:] & invested[start-1:-1]) + start + 1
    segments = np.split(book.daily_returns[start:], end - start)
    runs = [float(np.prod(1 + part)) for part in segments if len(part)]
    gains = sorted((g for g in runs if g > 1), reverse=True)
    without = float(np.prod(runs) / np.prod(gains[:3]) - 1)
    return {
        "exposure_runs": int(len(end) + invested[-1]),
        "winning_runs": len(gains),
        "without_best_3_runs": without,
        "depends_on_best_runs": bool(np.prod(runs) > 1 and without <= 1e-12),
    }


def audit_trials(
    trials: dict[str, SpotLedger], benchmark: SpotLedger, *,
    calibration_start: str, evaluation_start: str, block_days: int,
    draws: int = 999, seed: int = 0,
) -> dict:
    """Select once on calibration wealth and report untouched evaluation diagnostics.

    Supply all attempted rules, with any fitting restricted to the earlier prefix.
    This audits aligned replay outcomes, not how their signals were produced.
    Bootstrap tests concern daily arithmetic excess, distinct from compound growth.
    """
    dates = benchmark.dates
    a, b = (bisect_left(dates, d) for d in (calibration_start, evaluation_start))
    n = len(dates) - b
    if not trials or not 0 < a < b < len(dates) or any(x >= y for x, y in zip(dates, dates[1:])):
        raise ValueError("require trials and ordered, nonempty fit/calibration/evaluation periods")
    if block_days < 1 or 2 * block_days > n or draws < 1:
        raise ValueError("require positive draws and at least two evaluation blocks")
    for book in [benchmark, *trials.values()]:
        r = book.daily_returns
        if book.dates != dates or r.shape != (len(dates),) or not np.isfinite(r).all() or (r < -1).any():
            raise ValueError("incomparable trial dates or invalid returns")
        if np.any(book.stale_value[[a-1, b-1, -1]] > 0) or book.equity[b-1] <= 0:
            raise ValueError("unresolved valuation at a boundary or no evaluation capital")
    names = list(trials)
    matrix = np.column_stack([book.daily_returns for book in trials.values()])
    scores = np.prod(1 + matrix[a:b], axis=0) - 1
    # Ignore floating-point dust when breaking ties in declaration order.
    winner = int(np.flatnonzero(np.isclose(scores, scores.max(), rtol=1e-12, atol=1e-14))[0])
    selected = names[winner]
    holdout = matrix[b:]
    totals = np.prod(1 + holdout, axis=0) - 1
    base = benchmark.daily_returns[b:]
    benchmark_return = float(np.prod(1 + base) - 1)
    curve = np.r_[1., np.cumprod(1 + holdout[:, winner])]

    # Paired circular blocks retain local dependence and cross-rule correlation.
    # Impose zero mean on every rule under the null. Compare the chosen mean
    # to both its own null and the maximum across the entire submitted family.
    excess = holdout - base[:, None]
    means = excess.mean(axis=0)
    rng = np.random.default_rng(seed)
    blocks = (n + block_days - 1) // block_days
    boot = np.empty((draws, len(trials)))
    for i in range(draws):
        offsets = rng.integers(n, size=(blocks, 1))
        idx = (offsets + np.arange(block_days)).ravel()[:n] % n
        boot[i] = excess[idx].mean(axis=0)
    null = boot - means
    observed = means[winner]
    return {
        "counts": {"fit": a, "calibration": b-a, "evaluation": n},
        "trials": len(names), "selected": selected,
        "calibration_returns": dict(zip(names, scores.tolist())),
        "evaluation_returns": dict(zip(names, totals.tolist())),
        "evaluation_return": float(totals[winner]),
        "evaluation_drawdown": float(np.min(curve / np.maximum.accumulate(curve)) - 1),
        "evaluation_rank": 1 + int(np.sum((totals > totals[winner]) &
                                         ~np.isclose(totals, totals[winner], rtol=1e-12, atol=1e-14))),
        "benchmark_return": benchmark_return,
        "loses_to_benchmark": bool(totals[winner] < benchmark_return),
        "fraction_beating_benchmark": float(np.mean(totals > benchmark_return)),
        "mean_daily_excess": float(observed),
        "mean_excess_interval": np.quantile(boot[:, winner], [.025, .975]).tolist(),
        "single_p": (1 + int(np.sum(null[:, winner] >= observed))) / (draws + 1),
        "family_p": (1 + int(np.sum(null.max(axis=1) >= observed))) / (draws + 1),
        "block_days": block_days, "draws": draws, "seed": seed,
        **trials[selected].execution_summary(b),
        **_run_diagnostics(trials[selected], b),
    }


def synthetic_preflight() -> dict:
    """Run deterministic failure scenarios through the actual momentum and fill engines.

    The first 80 days provide indicator history, the next 80 choose a lookback,
    and the last 80 contain the shock. These paths are deliberately artificial.
    """
    dates = tuple((date(2020, 1, 1) + timedelta(days=t)).isoformat() for t in range(240))
    results = {}
    for scenario in ("frozen_bankruptcy", "overnight_gap", "thin_market", "whipsaw", "one_rally"):
        price = 10 * np.exp(.003 * np.arange(len(dates)))
        # Give the lookbacks distinct calibration histories before the shock.
        price[80:140] *= np.exp(.08 * np.sin(np.arange(60) / 4))
        volume = np.full(len(dates), 1.e6)
        depth = np.full((len(dates), 1), 1.e6)
        events = {}
        if scenario == "frozen_bankruptcy":
            depth[170:180] = 0
            price[170:180] *= .2
            events["A"] = (dates[180], 0.)
            price = price[:180]
        elif scenario == "overnight_gap":
            price[170:] *= .25
        elif scenario == "thin_market":
            volume[169:] = 10.
            price[170:] *= np.exp(-.03 * np.arange(70))
        elif scenario == "whipsaw":
            price[160:] = price[159] * np.tile([1.15, .85, .85, 1.15], 20)
        else:
            price[160:] = price[159]
            price[160:180] *= np.exp(.05 * np.arange(20))
            price[180:] = price[179]
        rows = [dict(date=d, open=p, high=p, low=p, close=p, volume=v)
                for d, p, v in zip(dates, price, volume)]
        market = build_spot_universe(dates, {"A": rows}, settlements=events)

        def execute(weights):
            return run_spot_replay(market, weights, initial_cash=1000., participation=.01,
                                   open_depth=depth)

        cash = execute(np.tile([0., 1.], (len(dates), 1)))
        trials = {}
        for window in (5, 10, 20):
            w = strategy_dual_momentum_gtaa(
                market.panel, ("A",), cash_symbol=None, observed=market.observed,
                lookback_days=window, trend_sma_days=window, vol_lookback=window,
                top_n=1, rebalance_every=1, stagger_days=1, trading_days_per_year=365,
            )
            trials[str(window)] = execute(w)
        report = audit_trials(trials, cash, calibration_start=dates[80],
                              evaluation_start=dates[160], block_days=5)
        results[scenario] = report
    return results


if __name__ == "__main__":
    print(json.dumps(synthetic_preflight(), indent=2, allow_nan=False))
