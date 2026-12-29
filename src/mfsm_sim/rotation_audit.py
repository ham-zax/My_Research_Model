"""Offline US rotation comparison. No fetching, parameter search or simulated crowd signals."""
from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import date
import hashlib
import json
from pathlib import Path

import numpy as np

from .real_backtest import compute_metrics
from .real_data import SpotMarketPanel
from .real_strategies import strategy_buy_and_hold
from .reality_engine import (FrictionConfig, calibrate_reality_model, generate_alternate_history,
                             run_realistic_spot_backtest)
from .spot_replay import fund_universe, run_spot_replay
from .structural_alpha import strategy_haa_with_vix_and_overnight
from .structural_data import VolatilityRadarPanel


FUNDS = ("SPY", "QQQ", "IWM", "EFA", "EEM", "GLD", "XLK", "XLE", "TIP", "IEF", "BIL")
RADAR = ("VIX", "VIX3M")
FRICTION = FrictionConfig(base_fee_bps=10, base_spread_bps=4, panic_slippage_mult=3.5)
WARMUP = 252


def read_bars(path: Path, *, indicator=False):
    """Validate raw rows before indexing, so duplicate sessions cannot overwrite earlier rows."""
    raw = path.read_bytes()
    rows = json.loads(raw)
    by_day = {}
    previous = ""
    for row in rows:
        day = row["date"]
        if date.fromisoformat(day).isoformat() != day or day <= previous:
            raise ValueError(f"{path.name}: duplicate or unordered session {day}")
        o, h, low, c, adj, v = values = [
            row[k] for k in ("open", "high", "low", "close", "adj_close", "volume")]
        if not (np.isfinite(values).all() and 0 < low <= min(c, o) <= max(c, o) <= h
                and adj > 0 and v >= 0 and (indicator or v > 0)):
            raise ValueError(f"{path.name}: invalid bar {day}")
        by_day[day] = row
        previous = day
    if not rows:
        raise ValueError(f"{path.name}: empty input")
    return by_day, hashlib.sha256(raw).hexdigest()


def load_us(root: Path, start: str, end: str):
    """SPY trading calendar, exact daily matches, no future filling or default VIX."""
    tables, hashes = {}, {}
    for symbol in FUNDS + RADAR:
        tables[symbol], hashes[symbol] = read_bars(root / f"{symbol}.json", indicator=symbol in RADAR)
    days = tuple(d for d in tables["SPY"] if start <= d <= end)
    if len(days) <= WARMUP or days[0] != start or days[-1] != end:
        raise ValueError("require exact start and end sessions plus 252 warmup sessions")
    for symbol, rows in tables.items():
        missing = set(days) - rows.keys()
        if missing:
            raise ValueError(f"{symbol}: missing {len(missing)} sessions from {min(missing)}")
        if symbol in FUNDS and any(start <= d <= end and d not in tables["SPY"] for d in rows):
            raise ValueError(f"{symbol}: extra session absent from SPY")
    def column(field):
        return np.array([[tables[s][d][field] for s in FUNDS] for d in days], dtype=float)

    p = SpotMarketPanel("US", FUNDS, days, *(column(k) for k in
                        ("adj_close", "close", "open", "high", "low", "volume")))
    adjustment = p.close / p.raw_close
    if np.any(np.abs(np.diff(np.log(adjustment), axis=0)) > .2):
        raise ValueError("large change in adjustment factor requires review")
    radar = VolatilityRadarPanel(days, *(np.array([tables[s][d]["close"] for d in days])
                                         for s in RADAR))
    return p, radar, hashes


def permute_blocks(panel, radar, *, block: int, seed: int, start: int = WARMUP, months=False):
    """Reorder intact synchronous return blocks without replacement, never price levels."""
    if block < 1 or not 1 <= start < panel.n_days or radar.dates != panel.dates:
        raise ValueError("invalid block, start or radar alignment")
    rows = np.arange(start, panel.n_days)
    if months:
        ordinal = np.array([12 * int(d[:4]) + int(d[5:7]) for d in panel.dates[start:]])
        cuts = np.flatnonzero(np.diff((ordinal - ordinal[0]) // block)) + 1
    else:
        cuts = np.arange(block, len(rows), block)
    blocks = np.split(rows, cuts)
    permutation = np.random.default_rng(seed).permutation(len(blocks))
    order = np.concatenate([np.arange(start)] + [blocks[i] for i in permutation])
    # Preserve close-to-close growth, the raw intraday move, dollar volume and radar.
    close = panel.close[0] * np.cumprod(1 + panel.returns()[order], axis=0)
    factor = close / panel.raw_close[order]
    shuffled = replace(panel, close=close, raw_close=close, open=panel.open[order]*factor,
                       high=panel.high[order]*factor, low=panel.low[order]*factor,
                       volume=panel.volume[order]/factor)
    return shuffled, VolatilityRadarPanel(panel.dates, radar.vix[order], radar.vix3m[order])


def _targets(p, v):
    return {
        "rotation": strategy_haa_with_vix_and_overnight(p, v, use_vix_radar=True, vix_panic_cut=.5),
        "stocks": strategy_buy_and_hold(p, "SPY"),
    }


def _legacy(p, targets):
    """Reference-only bridge to the original study. No changes to its scoring conventions."""
    return {name: run_realistic_spot_backtest(
        name, p, w, friction=FRICTION, cash_col_index=p.idx("BIL"),
        eval_start_index=WARMUP,
    ).metrics["full"] for name, w in targets.items()}


def replay_funds(p, targets, *, start=WARMUP, delay=1, friction=FRICTION, initial_cash=10_000.):
    """Use one ledger across markets. The reserve ETF remains a traded security."""
    if not 1 <= start < p.n_days:
        raise ValueError("empty evaluation interval")
    universe = fund_universe(p)
    scores = {}
    for name, w in targets.items():
        if w.shape != p.close.shape:
            raise ValueError("fund targets must have one column per asset")
        # Both strategies pay entry costs. No warmup positions or P&L.
        orders = np.column_stack((w, np.zeros(p.n_days)))
        orders[:start-1] = 0.
        orders[:start-1, -1] = 1.
        b = run_spot_replay(universe, orders, initial_cash=initial_cash, participation=.01,
                            delay=delay, friction=friction, trading_days_per_year=252)
        turnover = (abs(b.fills) * universe.panel.open).sum(axis=1)
        nav = np.r_[b.initial_cash, b.equity[:-1]]
        scores[name] = compute_metrics(
            p.dates[start:], b.daily_returns[start:], (turnover/nav)[start:],
            (b.cash/b.equity)[start:], 252)
        scores[name].update(b.execution_summary(start))
    return scores


def summarize(pairs):
    """Compute paired differences before aggregating. Paths are not independent evidence."""
    report = {}
    for key in ("cagr", "sharpe", "max_drawdown"):
        r, s = np.array([[pair[name][key] for name in ("rotation", "stocks")]
                         for pair in pairs]).T
        delta = r - s
        report[key] = dict(rotation=float(np.median(r)), stocks=float(np.median(s)),
                           median_difference=float(np.median(delta)),
                           p10_p90_difference=np.quantile(delta, [.1, .9]).tolist(),
                           rotation_wins=int(np.sum(delta > 0)), paths=len(pairs))
    return report


def volume_flags(p):
    """Flag 100-fold changes from a trailing median without changing input quotes."""
    windows = np.lib.stride_tricks.sliding_window_view(p.volume, 20, axis=0)
    ratio = p.volume[20:] / np.median(windows[:-1], axis=-1)
    return [(p.dates[t+20], p.symbols[j], float(p.volume[t+20, j]))
            for t, j in zip(*np.where((ratio < .01) | (ratio > 100)))]


def audit(root: Path, *, paths=40, older: Path | None = None):
    p, v, hashes = load_us(root, "2019-01-02", "2026-11-19")
    targets = _targets(p, v)
    report = dict(sha256=hashes, sessions=p.n_days, volume_flags=volume_flags(p),
                  legacy_real=_legacy(p, targets), real=replay_funds(p, targets),
                  delayed=replay_funds(p, targets, delay=2),
                  double_cost=replay_funds(p, targets, friction=replace(
                      FRICTION, base_fee_bps=20, base_spread_bps=8)))
    if older is not None:
        old, radar, digest = load_us(older, "2007-05-30", "2018-12-31")
        report["older"] = dict(sha256=digest, volume_flags=volume_flags(old),
                               real=replay_funds(old, _targets(old, radar)))
    # Reproduce the legacy generator separately: 1,260 sessions including warmup.
    model = calibrate_reality_model(p, anchor_symbol="SPY", radar=v, mean_block_length=15)
    legacy, shared = [], []
    for seed in range(9000, 9000+paths):
        sim, radar, _ = generate_alternate_history(model, n_days=1260, seed=seed)
        target = _targets(sim, radar)
        legacy.append(_legacy(sim, target))
        shared.append(replay_funds(sim, target))
    report["legacy_generator"] = {"legacy_engine": summarize(legacy), "ledger": summarize(shared)}
    report["blocks"] = {}
    for label, length, calendar in (("15_sessions", 15, False), ("3_months", 3, True),
                                    ("6_months", 6, True), ("12_months", 12, True)):
        pairs = []
        for seed in range(9000, 9000+paths):
            q, radar = permute_blocks(p, v, block=length, months=calendar, seed=seed)
            pairs.append(replay_funds(q, _targets(q, radar)))
        report["blocks"][label] = summarize(pairs)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data/real_spot/yahoo_etfs"))
    parser.add_argument("--older", type=Path)
    parser.add_argument("--paths", type=int, default=40)
    args = parser.parse_args()
    if args.paths < 1:
        parser.error("paths must be positive")
    print(json.dumps(audit(args.root, paths=args.paths, older=args.older), indent=2, allow_nan=False))
