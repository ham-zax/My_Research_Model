"""Frozen research log #010/#018. Inputs are UTC Bitstamp BTC/USD bars."""
import json
from pathlib import Path

import numpy as np

from .reality_engine import FrictionConfig
from .spot_replay import build_spot_universe, run_spot_replay

START = 366
DATES = tuple(map(str, np.arange("2012-01-01", "2020-10-01", dtype="datetime64[D]")))


def prepare(rows):
    days = [r["date"] for r in rows]
    if any(a >= b for a, b in zip(days, days[1:])) or set(days) - set(DATES):
        raise ValueError("duplicate, unordered or out of range")
    u = build_spot_universe(DATES, {"BTC": [r for r in rows if float(r["volume"]) != 0]})
    if not u.observed[:START-201].any() or (~u.observed[START:]).mean() > .01:
        raise ValueError("insufficient history or >1% missing, stop for review")
    return u


def plan(close, start=START):
    # One entire UTC day passes between close and open.
    c = close[:-2]
    votes = np.zeros(len(c))
    for n in (50, 100, 200):
        avg = np.lib.stride_tricks.sliding_window_view(c, n).mean(axis=1)
        votes[n-1:] += c[n-1:] > avg
    return votes[start-2:] / 3


def replay(u, weights, fee, every=None, start=START):
    n = len(weights)
    w = np.r_[np.zeros(start-2), weights, 0., 0.]
    trade = np.r_[True, np.diff(weights) != 0] if every is None else np.arange(n) % every == 0
    depth = np.zeros_like(u.panel.volume)
    depth[start:, 0] = trade * u.panel.volume[start-1:-1, 0] * u.observed[start-2:-2, 0]
    return run_spot_replay(u, np.column_stack((w, 1-w)), initial_cash=10000,
                           participation=.01, delay=2, open_depth=depth,
                           friction=FrictionConfig(fee, 0, 0))


def sharpe(r):
    sd = np.std(r, axis=0, ddof=1)
    return np.divide(np.mean(r, axis=0)*np.sqrt(365), sd,
                     out=np.zeros_like(sd), where=sd > 0)


def shifted(u, w, offsets, start=START):
    """Batch single-asset equivalent of the ledger, checked against individual replays."""
    p = u.panel
    cash = np.full(len(offsets), 10000.)
    units = np.zeros_like(cash)
    nav = cash.copy()
    returns = np.empty((len(w), len(offsets)))
    for i in range(len(w)):
        t = start+i
        target = w[(i-offsets) % len(w)]
        if u.observed[t, 0] and u.observed[t-2, 0]:
            price = p.open[t, 0]
            limit = .01*p.volume[t-1, 0]
            delta = (target*(cash+units*price)-units*price)/price
            delta = np.where(target == 0, -units, delta)
            delta = np.clip(delta, -limit, limit)
            delta = np.minimum(delta, cash/(price*1.0035))
            if i:
                delta[target == prev] = 0
            cash = np.maximum(0, cash - price*(delta + abs(delta)*.0035))
            units += delta
        prev = target
        value = cash + units*p.close[t, 0]
        returns[i] = value/nav-1
        nav = value
    return sharpe(returns)


def summary(r):
    wealth = np.r_[1., np.cumprod(1+r)]
    dd = wealth/np.maximum.accumulate(wealth)-1
    peaks = np.flatnonzero(dd == 0)
    return dict(sharpe=float(sharpe(r)), growth=float(wealth[-1]-1),
                annual=float(wealth[-1]**(365/len(r))-1), drawdown=float(dd.min()),
                underwater_days=int(np.diff(np.r_[peaks, len(dd)]).max()-1))


def describe(b):
    r = b.daily_returns[START:]
    held = b.units[START:, 0] > 0
    edges = np.diff(np.r_[0, held, 0])
    periods = list(zip(np.where(edges == 1)[0], np.where(edges == -1)[0]+1))
    reduced = r.copy()
    for a, z in sorted(periods, key=lambda x: np.prod(1+r[slice(*x)]), reverse=True)[:3]:
        reduced[a:z] = 0
    return dict(**summary(r), halves=[summary(x) for x in np.array_split(r, 2)],
                periods=len(periods), without_best_three=summary(reduced),
                trades=int(np.count_nonzero(b.fills)), fees=float(b.fees.sum()),
                average_weight=float(np.mean(1-b.cash[START:]/b.equity[START:])))


def study(u):
    w = plan(u.panel.close[:, 0])
    base = describe(replay(u, w, 35))
    mix = np.full_like(w, base["average_weight"])
    report = {}
    for fee in (35, 70):
        report[str(fee)] = dict(rule=base if fee == 35 else describe(replay(u, w, fee)),
                                mix=describe(replay(u, mix, fee, every=30)),
                                bitcoin=describe(replay(u, np.ones_like(w), fee)),
                                cash=describe(replay(u, np.zeros_like(w), fee)))
    offsets, counts = np.unique(np.random.default_rng(0).integers(60, len(w)-59, 9999),
                                return_counts=True)
    scores = shifted(u, w, np.r_[0, offsets])
    np.testing.assert_allclose(scores[0], base["sharpe"], atol=1e-10, rtol=0)
    scores = scores[1:]
    p = (1+int(counts[scores >= base["sharpe"]-1e-12].sum()))/10000
    report.update(p=p, unique_shifts=len(offsets), gates=[
        base["sharpe"]-report["35"]["mix"]["sharpe"] >= .20, p <= .10,
        report["70"]["rule"]["sharpe"] > report["70"]["mix"]["sharpe"]])
    return report


def aggregate(lines):
    """Only traded minutes supply OHLC. Empty minutes can contain stale marks."""
    import math
    first = 1325376000
    last = first-60
    days = {}
    gaps = []
    for row in lines:
        ts, o, h, low, c, volume = map(float, row.split(b","))
        if ts >= first+86400*len(DATES):
            break
        if ts < first or ts <= last or ts % 60 or not math.isfinite(volume) or volume < 0:
            raise ValueError(f"invalid timestamp or volume at {ts}")
        day = DATES[int(ts-first)//86400]
        if ts-last != 60:
            gaps.append((day, int((ts-last)/60-1)))
        last = ts
        if volume == 0:
            continue
        if not 0 < low <= min(o, c) <= max(o, c) <= h < math.inf or not math.isfinite(c):
            raise ValueError(f"invalid trade at {ts}")
        bar = days.setdefault(day, dict(date=day, open=o, high=h, low=low, volume=0.))
        bar.update(high=max(h, bar["high"]), low=min(low, bar["low"]), close=c,
                   volume=bar["volume"]+volume)
    return list(days.values()), gaps


if __name__ == "__main__":
    import argparse
    import hashlib
    import zipfile

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--score", action="store_true")
    args = parser.parse_args()
    archive = args.archive
    with archive.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    with zipfile.ZipFile(archive) as z, z.open("btcusd_1-min_data.csv") as f:
        if next(f).strip() != b"Timestamp,Open,High,Low,Close,Volume":
            raise ValueError("unexpected columns")
        bars, gaps = aggregate(f)
    u = prepare(bars)
    audit = dict(sha256=digest, traded_days=len(bars), minute_gaps=gaps,
                 missing=[d for d, present in zip(DATES, u.observed[:, 0]) if not present],
                 flags=[b for b in bars if b["high"]/b["low"] > 1.6],
                 close_jumps=[DATES[i+1] for i in np.where(
                     abs(np.diff(np.log(u.panel.close[:, 0]))) > .35)[0]])
    if args.score:
        audit["result"] = study(u)
    print(json.dumps(audit, allow_nan=False, indent=2))
