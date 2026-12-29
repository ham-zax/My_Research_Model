"""Synthetic calibration of the shared one-sided statistical screen, not trading returns."""
import argparse
import json
import numpy as np

from .strategy_lab import family_test


def scenarios(rng, n=720):
    # All nulls have zero unconditional mean. The unit is daily excess return.
    x = rng.standard_normal(n)
    yield "independent", x[None], 63
    yield "short_history", x[None, :126], 63
    yield "clustered", (rng.standard_t(4, n)*np.repeat(rng.lognormal(size=24), 30))[None], 63
    yield "persistent", np.convolve(rng.normal(size=n+19), np.ones(20)/np.sqrt(20), "valid")[None], 21
    yield "rare_loss", (.01-(rng.random(n) < .01).astype(float))[None], 63
    yield "ten_ideas", rng.standard_normal((10, n)), 63
    yield "positive_control", (x+.05/.10/np.sqrt(252))[None], 63
    yield "strong_control", (x+.20/.10/np.sqrt(252))[None], 63
    # Same moving-average dependence, scaled to 10% long-run annual volatility.
    serial = np.convolve(x, np.ones(20)/20, "valid")
    yield "persistent_control", (serial+.05/.10/np.sqrt(252))[None], 21


def audit(cases, seed, test=family_test):
    rng = np.random.default_rng(seed)
    rates, baseline = {}, {}
    for _ in range(cases):
        for name, x, block in scenarios(rng):
            x = x*.10/np.sqrt(252)
            r = test(x, np.zeros_like(x), 0, block=block, seed=42)
            baseline[name] = baseline.get(name, 0)+int(r["bootstrap_best_p"] <= .10)
            rates[name] = rates.get(name, 0)+int(r["best_trial_family_p"] <= .10)
    return dict(cases=cases, seed=seed, original=baseline, passes=rates)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=813)
    args = parser.parse_args()
    print(json.dumps(audit(args.cases, args.seed)))
