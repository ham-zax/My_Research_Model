"""Exploratory #022 Bitcoin comparisons. No selection or new market data."""
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from .bitcoin_branches import measure, retry
from .bitcoin_test import DATES, START, aggregate, plan, prepare
from .spot_replay import build_spot_universe


def downside(r):
    return float(np.sqrt(365*np.mean(np.minimum(r, 0.)**2)))


def signals(close, volume, start):
    """Each element names the target for an open, using the close two rows earlier."""
    if start < 203:
        raise ValueError("need 200 closes plus confirmation and delay")
    base = plan(close, start-2)
    returns = close[1:]/close[:-1]-1
    confirmed, protected = [], []
    held, stopped = 0., False
    for i, t in enumerate(range(start-2, len(close)-2)):
        target = base[i+2]/2
        held = min(held, target)
        if volume[t] > np.median(volume[t-20:t]):
            held = max(held, min(base[i:i+3])/2)
        confirmed.append(held)
        if stopped:
            if close[t] >= close[t-6:t+1].max():
                stopped = False
        elif (close[t] <= .9*close[t-29:t+1].max()
              and downside(returns[t-7:t]) > downside(returns[t-37:t-7])):
            stopped = True
        protected.append(0. if stopped else target)
    w = base[2:]
    return dict(original=w, half=w/2, quarter=w/4, confirm=np.array(confirmed),
                stress_exit=np.array(protected))


def metrics(u, weights, fee, start, every=None, trim_band=None):
    b = retry(u, weights, fee, every, start, trim_band=trim_band)
    result = measure(b, start)
    r = b.daily_returns[start:]
    result.update(downside=downside(r), peak_weight=float(max(1-b.cash[start:]/b.equity[start:])),
                  worst_month=float(np.expm1(np.convolve(np.log1p(r), np.ones(30), "valid").min())))
    return result


def match(passive, target):
    """Bisect a passive allocation, reporting residual mismatch even at the boundary."""
    lo, hi = 0., 1.
    for _ in range(10):
        mid = (lo+hi)/2
        if passive(mid)["downside"] < target:
            lo = mid
        else:
            hi = mid
    return min((lo, hi), key=lambda x: abs(passive(x)["downside"]-target))


def transition_paths(u, start):
    paths = signals(u.panel.close[:, 0], u.panel.volume[:, 0], start)
    # Post-hoc drift diagnostic. Revisit the same smaller targets at every open.
    paths.update(daily_half=paths["half"], daily_quarter=paths["quarter"])
    return {name: (w, 1 if name.startswith("daily_") else None, None)
            for name, w in paths.items()}


def window(u, start, calibration=None, paths=transition_paths):
    from functools import lru_cache

    @lru_cache(None)
    def passive(weight, fee=35):
        return metrics(u, np.full(len(u.panel.dates)-start, float(weight)), fee, start, 30)

    report = {}
    for name, (weights, every, band) in paths(u, start).items():
        rule = metrics(u, weights, 35, start, every, band)
        share = match(passive, rule["downside"])
        row = dict(rule=rule, hindsight_weight=share, hindsight=passive(share))
        if calibration is not None:
            fixed = calibration[name]["hindsight_weight"]
            row.update(fixed_weight=fixed, fixed=passive(fixed),
                       double_rule=metrics(u, weights, 70, start, every, band),
                       double_fixed=passive(fixed, 70))
        report[name] = row
    return report


def study(bars, paths=transition_paths):
    u = prepare(bars)
    cut = DATES.index("2018-01-01")
    past = build_spot_universe(DATES[:cut], {"BTC": [b for b in bars if b["date"] < DATES[cut]]})
    calibration = window(past, DATES.index("2016-01-01"), paths=paths)
    return dict(calibration=calibration, evaluation=window(u, cut, calibration, paths),
                full=window(u, START, paths=paths))


def read_archive(root):
    archive = root/"stamp.zip"
    with archive.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != json.loads(
                (root/"score.json").read_bytes())["sha256"]:
            raise ValueError("archive differs from #019")
    with ZipFile(archive) as z, z.open("btcusd_1-min_data.csv") as f:
        next(f)
        bars, _ = aggregate(f)
    return bars


if __name__ == "__main__":
    root = Path("data/bitcoin")
    result = study(read_archive(root))
    prior = json.loads((root/"branches.json").read_bytes())
    for section, reference in (("full", "retry"), ("evaluation", "restart_2018")):
        for field in ("annual", "drawdown", "sharpe", "trades", "fees"):
            np.testing.assert_allclose(result[section]["original"]["rule"][field],
                                       prior[reference]["rule"][field], rtol=1e-10)
    print(json.dumps(result, indent=2, allow_nan=False))
