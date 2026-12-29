"""Exploratory execution and cycle attribution on the already scored Bitcoin sample."""
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from .bitcoin_test import START, aggregate, plan, prepare, replay, summary
from .reality_engine import FrictionConfig
from .spot_replay import run_spot_replay


def retry(u, weights, fee, every=None, start=START, *, trim_band=None):
    w = np.r_[np.zeros(start-2), weights, 0., 0.]
    schedule = np.zeros(len(w), bool)
    schedule[start-2:-2] = (np.r_[True, np.diff(weights) != 0] if every is None
                             else np.arange(len(weights)) % every == 0)
    return run_spot_replay(u, np.column_stack((w, 1-w)), initial_cash=10000,
                           participation=.01, delay=2, retry_schedule=schedule,
                           friction=FrictionConfig(fee, 0, 0), trim_band=trim_band)


def regimes(close, start):
    """Classify by the last available 90- and 30-day moves, never future peaks."""
    t = np.arange(start, len(close))-2
    up = close[t] > close[t-90]
    rising = close[t] > close[t-30]
    return np.where(up, np.where(rising, "rally", "pullback"),
                    np.where(rising, "bounce", "decline"))


def episodes(book, start):
    held = book.units[start:, 0] > 0
    edges = np.diff(np.r_[0, held, 0])
    return [slice(int(a), min(int(b)+1, len(held)))
            for a, b in zip(np.where(edges == 1)[0], np.where(edges == -1)[0])]


def attribution(u, rule, mix, start):
    dates = np.array(u.panel.dates[start:])
    r, m = (b.daily_returns[start:] for b in (rule, mix))
    gain = np.log1p(r)-np.log1p(m)
    state = regimes(u.panel.close[:, 0], start)
    exposure = 1-rule.cash[start:]/rule.equity[start:]
    cycles = {}
    for name in np.unique(state):
        mask = state == name
        cycles[str(name)] = dict(days=int(mask.sum()), log_gain=float(gain[mask].sum()),
                                 exposure=float(exposure[mask].mean()))
    best = sorted(episodes(rule, start), key=lambda s: np.log1p(r[s]).sum(), reverse=True)[:3]
    keep = np.ones(len(r), bool)
    winners = []
    for s in best:
        keep[s] = False
        winners.append(dict(first=str(dates[s.start]), last=str(dates[s.stop-1]),
                            rule=float(np.prod(1+r[s])-1), mix=float(np.prod(1+m[s])-1)))
    years = np.array([d[:4] for d in dates])
    return dict(cycles=cycles, top=winners, log_gain=float(gain.sum()),
                without_top=[summary(x*keep) for x in (r, m)],
                yearly_log_gain={str(y): float(gain[years == y].sum()) for y in np.unique(years)})


def measure(b, start):
    return dict(**summary(b.daily_returns[start:]), trades=int(np.count_nonzero(b.fills)),
                fees=float(b.fees.sum()), exposure=float(np.mean(1-b.cash[start:]/b.equity[start:])),
                first_quarter=float(np.mean(1-b.cash[start:start+90]/b.equity[start:start+90])))


def study(u, frozen):
    report = {}
    for name, engine, start, fee, daily in [
        ("original", replay, START, 35, False), ("retry", retry, START, 35, False),
        ("double", retry, START, 70, False), ("daily_both", retry, START, 35, True),
        ("restart_2014", retry, START+365, 35, False),
        ("restart_2018", retry, u.panel.dates.index("2018-01-01"), 35, False),
    ]:
        weights = plan(u.panel.close[:, 0], start)
        rule = engine(u, weights, fee, 1 if daily else None, start)
        mix = engine(u, np.full_like(weights, frozen["rule"]["average_weight"]),
                     fee, 1 if daily else 30, start)
        hold = engine(u, np.ones_like(weights), fee, None, start)
        record = {k: measure(b, start) for k, b in
                  (("rule", rule), ("mix", mix), ("bitcoin", hold))}
        if name == "original":
            for k, metrics in record.items():
                for field in ("sharpe", "annual", "drawdown", "trades", "fees"):
                    np.testing.assert_allclose(metrics[field], frozen[k][field], rtol=1e-10)
        record.update(attribution(u, rule, mix, start))
        if name in ("retry", "restart_2014", "restart_2018"):
            # Retrospective yardstick only. Never feed this weight into the rule.
            matched = retry(u, np.full_like(weights, record["rule"]["exposure"]), fee, 30, start)
            record["matched"] = measure(matched, start)
            record["matched_attribution"] = attribution(u, rule, matched, start)
        report[name] = record
    return report


if __name__ == "__main__":
    root = Path("data/bitcoin")
    archive = root/"stamp.zip"
    with archive.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    saved = json.loads((root/"score.json").read_bytes())
    if digest != saved["sha256"]:
        raise ValueError("archive differs from frozen test")
    with ZipFile(archive) as z, z.open("btcusd_1-min_data.csv") as f:
        next(f)
        bars, _ = aggregate(f)
    print(json.dumps(study(prepare(bars), saved["result"]["35"]), indent=2, allow_nan=False))
