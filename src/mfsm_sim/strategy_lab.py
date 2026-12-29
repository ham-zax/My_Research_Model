"""Strategy rejection lab: benchmarks, components, walk-forward, robustness and gates.

Every book uses the shared cash ledger. Offline only. Prices after LOCK are refused so
they stay available for one forward confirmation.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, replace
import hashlib
from functools import lru_cache
from itertools import product
import json
from multiprocessing import get_context
from pathlib import Path

import numpy as np

from .rotation_audit import FRICTION, WARMUP, load_us, permute_blocks
from .spot_replay import fund_universe, run_spot_replay
from .structural_data import VolatilityRadarPanel

START, LOCK = "2007-05-30", "2026-11-19"
OFFENSIVE = ("SPY", "QQQ", "IWM", "EFA", "EEM", "GLD", "XLK", "XLE")
COMPONENTS = ("ranking", "floor", "canary", "airbag", "gradual", "bond_haven")
YEAR = 252

# Frozen before the first run. Changing a gate requires a new protocol name and log entry.
PROTOCOL = "us-rotation-lab-v1"
GATES = {
    "max_drawdown": -.25,          # owner's loss limit
    "min_sharpe_gain": .10,        # excess-over-bills Sharpe above the risk-matched mix
    "min_window_share": .60,       # walk-forward years beating the risk-matched mix
    "min_neighbour_share": .70,    # adjacent settings beating their own risk-matched mix
    "max_family_p": .10,           # one-sided, adjusted for every trial in this lab
}
ENVIRONMENTS = {
    "financial_crisis": ("2008-06-01", "2009-03-09"),
    "bull_2013_2017": ("2013-01-01", "2017-12-31"),
    "crash_2020": ("2020-02-19", "2020-03-23"),
    "recovery_2020_2021": ("2020-03-24", "2021-12-31"),
    "inflation_2022": ("2022-01-01", "2022-12-31"),
    "narrow_rally_2023_2025": ("2023-01-01", "2025-12-31"),
}


@dataclass(frozen=True)
class Rule:
    """The rotation with each part switchable. Defaults equal the current model."""
    ranking: bool = True      # hold the strongest funds, otherwise all equally
    floor: bool = True        # a fund must beat bills and be rising to be held
    canary: bool = True       # leave risk entirely when inflation-linked bonds fall
    airbag: bool = True       # halve risk when short-term volatility exceeds long-term
    gradual: bool = True      # average the last five daily targets
    bond_haven: bool = True   # hide in the better of bonds and bills, otherwise bills
    lookbacks: tuple[int, ...] = (21, 63, 126, 252)
    top_n: int = 3
    every: int = 21
    offset: int = 0
    exclude: str = ""


def rule_targets(p, radar, rule: Rule) -> np.ndarray:
    """Row t uses only data through close t."""
    if max(rule.lookbacks) > WARMUP or rule.every < 1 or not 1 <= rule.top_n <= len(OFFENSIVE):
        raise ValueError("invalid rule")
    risky = [p.idx(s) for s in OFFENSIVE if s != rule.exclude]
    bills, bonds, canary = (p.idx(s) for s in ("BIL", "IEF", "TIP"))
    raw = np.zeros(p.close.shape)
    raw[:, bills] = 1.
    target = raw[0].copy()
    ratio = radar.vix / radar.vix3m
    safe = np.isin(np.arange(p.n_assets), (bills, bonds))
    for t in range(WARMUP, p.n_days):
        if (t - WARMUP - rule.offset) % rule.every == 0:
            score = np.mean([p.close[t] / p.close[t-k] - 1 for k in rule.lookbacks], axis=0)
            haven = max((bonds, bills), key=lambda j: score[j]) if rule.bond_haven else bills
            target = np.zeros(p.n_assets)
            if rule.canary and score[canary] <= 0:
                target[haven] = 1.
            else:
                held = (sorted(risky, key=lambda j: score[j], reverse=True)[:rule.top_n]
                        if rule.ranking else risky)
                for j in held:
                    ok = not rule.floor or (score[j] > score[bills] and score[j] > 0)
                    target[j if ok else haven] += 1 / len(held)
        raw[t] = target
        if rule.airbag and ratio[t-2:t+1].mean() > 1.02:
            raw[t, ~safe] *= .5
            raw[t, bills] = max(0., 1 - np.delete(raw[t], bills).sum())
    if not rule.gradual:
        return raw
    total = np.cumsum(np.vstack((np.zeros(p.n_assets), raw)), axis=0)
    t = np.arange(1, p.n_days + 1)
    out = total[t] - total[np.maximum(0, t-5)]
    return out / out.sum(axis=1, keepdims=True)


def mix(p, **weights) -> np.ndarray:
    if any(x < 0 for x in weights.values()) or not np.isclose(sum(weights.values()), 1):
        raise ValueError("mix must be long-only and fully allocated")
    w = np.zeros(p.close.shape)
    for symbol, x in weights.items():
        w[:, p.idx(symbol)] = x
    return w


def moving_average(p) -> np.ndarray:
    """Stocks above their 200-session average, otherwise bills, on the rotation's schedule."""
    w = mix(p, BIL=1.)
    on = False
    for t in range(WARMUP, p.n_days):
        if (t - WARMUP) % 21 == 0:
            on = p.close[t, p.idx("SPY")] > p.close[t-199:t+1, p.idx("SPY")].mean()
        if on:
            w[t] = 0
            w[t, p.idx("SPY")] = 1.
    return w


@dataclass(frozen=True)
class Setup:
    """Execution assumptions, always shared by a strategy and its benchmark."""
    cost: float = 1.
    delay: int = 1
    capital: float = 10_000.


def replay(p, w, setup: Setup = Setup(), start: int = WARMUP) -> np.ndarray:
    """Net daily returns from `start`. Warmup is held in cash and entry costs are paid."""
    orders = np.column_stack((w, np.zeros(p.n_days)))
    orders[:start-1] = 0.
    orders[:start-1, -1] = 1.
    friction = replace(FRICTION, base_fee_bps=FRICTION.base_fee_bps * setup.cost,
                       base_spread_bps=FRICTION.base_spread_bps * setup.cost)
    return run_spot_replay(fund_universe(p), orders, initial_cash=setup.capital,
                           participation=.01, delay=setup.delay, friction=friction,
                           trading_days_per_year=YEAR).daily_returns[start:]


def measures(r, bills) -> dict:
    curve = np.r_[1., np.cumprod(1 + r)]
    peak = np.maximum.accumulate(curve)
    x = r - bills
    month = curve[21:] / curve[:-21] - 1 if len(r) >= 21 else np.array([curve[-1] - 1])
    days = np.arange(len(curve))
    sd = x.std(ddof=1) if len(x) > 1 else 0.
    return {
        "cagr": float(curve[-1] ** (YEAR / len(r)) - 1),
        "total": float(curve[-1] - 1),
        "vol": float(r.std(ddof=1) * YEAR**.5) if len(r) > 1 else 0.,
        "sharpe": float(x.mean() / sd * YEAR**.5) if sd > 1e-12 else 0.,
        "drawdown": float((curve / peak).min() - 1),
        "tail": float(np.sort(month)[:max(1, len(month) // 20)].mean()),
        "days_underwater": int((days - np.maximum.accumulate(
            np.where(curve >= peak, days, 0))).max()),
    }


def stock_share(r, stocks, bills) -> float:
    """Stock share giving r's volatility, capped at 100% because leverage is forbidden.

    It uses the whole scored period, so it is a yardstick and not a tradable rival.
    """
    lo, hi = 0., 1.
    if np.std(stocks) <= np.std(r):
        return 1.
    for _ in range(40):
        f = (lo + hi) / 2
        lo, hi = (f, hi) if np.std(f*stocks + (1-f)*bills) < np.std(r) else (lo, f)
    return hi


class Lab:
    def __init__(self, p, radar):
        if p.dates[-1] > LOCK:
            raise ValueError("prices after the lock date are reserved for forward confirmation")
        self.p, self.radar, self.dates = p, radar, np.array(p.dates[WARMUP:])
        self._base = {}

    def base(self, setup):
        if setup not in self._base:
            self._base[setup] = tuple(replay(self.p, mix(self.p, **{s: 1.}), setup)
                                      for s in ("SPY", "BIL"))
        return self._base[setup]

    def versus(self, r, setup=Setup()):
        """Returns of the risk-matched mix under the same execution, and its stock share."""
        stocks, bills = self.base(setup)
        f = stock_share(r, stocks, bills)
        return replay(self.p, mix(self.p, SPY=f, BIL=1-f), setup), f

    def compare(self, r, setup=Setup()):
        m, f = self.versus(r, setup)
        bills = self.base(setup)[1]
        a, b = measures(r, bills), measures(m, bills)
        return {"strategy": a, "matched": b, "stock_share": f,
                "gain": {k: a[k] - b[k] for k in ("cagr", "sharpe", "drawdown", "tail")}}, m


_LAB: Lab | None = None


def _trial(rule):
    r = replay(_LAB.p, rule_targets(_LAB.p, _LAB.radar, rule))
    result, m = _LAB.compare(r)
    return rule, r, m, result


def _pool(function, jobs, lab, workers):
    global _LAB
    _LAB = lab
    lab.base(Setup())
    if workers == 1:
        return [function(j) for j in jobs]
    with ProcessPoolExecutor(workers, mp_context=get_context("fork")) as pool:
        return list(pool.map(function, jobs))


def component_rules():
    return [Rule(**dict(zip(COMPONENTS, bits)))
            for bits in product((False, True), repeat=len(COMPONENTS))]


LOOKBACKS = ((63,), (126,), (189,), (252,), (21, 63, 126, 252))
CADENCES, SLOTS = (5, 21, 63), (2, 3, 4)


def setting_rules():
    return [Rule(lookbacks=a, every=b, top_n=c) for a, b, c in product(LOOKBACKS, CADENCES, SLOTS)]


def component_effects(results: dict) -> dict:
    """Average change from adding each part across every combination of the others."""
    report = {}
    for name in COMPONENTS:
        pairs = [(results[r]["strategy"], results[replace(r, **{name: False})]["strategy"],
                  results[r]["gain"], results[replace(r, **{name: False})]["gain"])
                 for r in results if getattr(r, name)]
        row = {}
        for key in ("cagr", "sharpe", "drawdown", "tail"):
            change = np.array([a[key] - b[key] for a, b, _, _ in pairs])
            row[key] = {"mean": float(change.mean()), "helped": float((change > 0).mean())}
        change = np.array([a["cagr"] - b["cagr"] for _, _, a, b in pairs])
        row["cagr_vs_matched"] = {"mean": float(change.mean()), "helped": float((change > 0).mean())}
        without = results[replace(Rule(), **{name: False})]
        row["removed_from_full"] = {k: without["strategy"][k] - results[Rule()]["strategy"][k]
                                    for k in ("cagr", "sharpe", "drawdown", "tail")}
        report[name] = row
    return report


def walk_forward(lab, returns: dict, *, fit_years=5, calibration_years=2, shortlist=10) -> dict:
    """Shortlist on the fit years, choose on calibration, trade the choice the next year.

    Choices are stitched into one target path and replayed, so switching costs are paid.
    """
    stocks, bills = lab.base(Setup())
    years = np.array([int(d[:4]) for d in lab.dates])
    first, last = years[0] + fit_years + calibration_years, years[-1]
    rules = list(returns)
    def score(rows):
        x = np.array([returns[r][rows] - bills[rows] for r in rules])
        return x.mean(axis=1) / np.maximum(x.std(axis=1), 1e-12)
    w = mix(lab.p, BIL=1.)
    chosen = []
    for year in range(first, last + 1):
        fit = (years >= year - fit_years - calibration_years) & (years < year - calibration_years)
        cal = (years >= year - calibration_years) & (years < year)
        keep = np.argsort(-score(fit), kind="stable")[:shortlist]
        rule = rules[keep[np.argmax(score(cal)[keep])]]
        rows = WARMUP + np.flatnonzero(years == year)
        # The close before the year is the first decision that affects it.
        rows = np.r_[rows[0] - 1, rows[:-1]]
        w[rows] = rule_targets(lab.p, lab.radar, rule)[rows]
        chosen.append((year, rule))
    start = WARMUP + int(np.flatnonzero(years == first)[0])
    sliced = slice(start - WARMUP, None)
    report = {}
    current = replay(lab.p, rule_targets(lab.p, lab.radar, Rule()), start=start)
    for name, r in (("selected", replay(lab.p, w, start=start)), ("current_model", current)):
        f = stock_share(r, stocks[sliced], bills[sliced])
        m = replay(lab.p, mix(lab.p, SPY=f, BIL=1-f), start=start)
        yearly = {}
        for year in range(first, last + 1):
            k = years[sliced] == year
            yearly[str(year)] = [float(np.prod(1 + r[k]) - 1), float(np.prod(1 + m[k]) - 1)]
        report[name] = {
            "strategy": measures(r, bills[sliced]), "matched": measures(m, bills[sliced]),
            "stock_share": f, "years": yearly,
            "window_share": float(np.mean([a > b for a, b in yearly.values()])),
        }
    report["choices"] = {str(y): asdict(r) for y, r in chosen}
    return report


@lru_cache(maxsize=7)
def _signs(k):
    return 1. - 2*((np.arange(1 << k)[:, None] >> np.arange(k)) & 1)


def _sign_check(x, block):
    """Enumerate shared sign flips of long contiguous blocks, including the observed signs.

    Exact under independent, jointly sign-symmetric block totals. A sensitivity
    check, not a guarantee for arbitrary dependence or skew. Shared flips preserve
    correlation between trials. Studentizing by the norm is invariant to flips.
    """
    k = min(14, x.shape[1] // block)
    if k < 8:
        return np.ones(len(x)), np.ones(len(x)), k
    single, family = np.zeros((2, len(x)))
    # Two origins protect against a single burst split across a boundary.
    # If lag-one dependence exceeds three white-noise standard errors, also
    # check separated block interiors. This is a diagnostic, not a promise
    # that a gap removes every form of serial dependence.
    centered = x - x.mean(axis=1, keepdims=True)
    rho = (centered[:, 1:]*centered[:, :-1]).sum(axis=1) / np.maximum(
        (centered**2).sum(axis=1), 1e-30)
    persistent = rho > 3/np.sqrt(x.shape[1])
    for offset in (0, x.shape[1] // (2*k), None):
        if offset is None:
            if not persistent.any():
                break
            chunks = [c[:, c.shape[1]//4 : c.shape[1]-c.shape[1]//4]
                      for c in np.array_split(x, k, axis=1)]
        else:
            chunks = np.array_split(np.roll(x, offset, axis=1), k, axis=1)
        totals = np.stack([chunk.sum(axis=1) for chunk in chunks])
        totals /= np.maximum(np.linalg.norm(totals, axis=0), 1e-15)
        # Batch trials so a large search never needs a 2**k by trials matrix.
        maxima = np.full(1 << k, -np.inf)
        thresholds = totals.sum(axis=0) - 1e-12
        if offset is None:
            thresholds[~persistent] = np.inf
        for i in range(0, len(x), 64):
            ix = slice(i, i+64)
            scores = _signs(k) @ totals[:, ix]
            maxima = np.maximum(maxima, scores.max(axis=1))
            single[ix] = np.maximum(single[ix], (scores >= thresholds[ix]).mean(axis=0))
        p = 1 - np.searchsorted(np.sort(maxima), thresholds) / len(maxima)
        family = np.maximum(family, p)
    return single, family, k


def family_test(strategies, matched, chosen: int, *, block=63, draws=1999, seed=0, annualization=YEAR) -> dict:
    """Require agreement between paired bootstrap and long-block sign tests."""
    if np.shape(strategies) != np.shape(matched) or block < 1 or draws < 1:
        raise ValueError("invalid paired inputs or resampling settings")
    x = np.asarray(strategies) - np.asarray(matched)
    if x.ndim != 2 or not np.isfinite(x).all() or not 0 <= chosen < len(x):
        raise ValueError("expected finite aligned trial returns and a valid choice")
    n = x.shape[1]
    if n < 2 * block:
        raise ValueError("need at least two blocks")
    mean = x.mean(axis=1)
    total = np.cumsum(np.hstack((np.zeros((len(x), 1)), x, x[:, :block])), axis=1)
    rng = np.random.default_rng(seed)
    blocks = int(np.ceil(n / block))
    # Each resample carries its own error estimate. Few long blocks make one fixed
    # estimate too confident and let luck through more often than stated.
    sums = (total[:, block:] - total[:, :-block])[:, :n] / block
    se = np.maximum(sums.std(axis=1, ddof=1) / blocks**.5, 1e-15)
    boot, null = np.empty((2, draws, len(x)))
    # Bound scratch memory and preserve the original sequence of random indices.
    batch = max(1, min(draws, 500_000 // (blocks * len(x))))
    for i in range(0, draws, batch):
        end = min(i+batch, draws)
        part = sums[:, rng.integers(n, size=(end-i, blocks))]
        boot[i:end] = part.mean(axis=2).T
        null[i:end] = (boot[i:end] - mean) / np.maximum(
            part.std(axis=2, ddof=1).T / blocks**.5, 1e-15)
    t = mean / se
    sign_p, sign_family, k = _sign_check(x, block)
    bootstrap = (1 + (null >= t).sum(axis=0)) / (draws + 1)
    joint = (1 + (null.max(axis=1, keepdims=True) >= t).sum(axis=0)) / (draws + 1)
    # A flat spread has no estimable sampling variance. Do not turn a
    # denominator floor (including rounding dust) into evidence of skill.
    invalid = sums.std(axis=1) <= 1e-14
    single = np.where(invalid, 1., np.maximum(bootstrap, sign_p))
    family = np.where(invalid, 1., np.maximum(joint, sign_family))
    return {
        "trials": len(x), "annual_gain": float(mean[chosen] * annualization),
        "interval_95": (np.quantile(boot[:, chosen], [.025, .975]) * annualization).tolist(),
        "bootstrap_best_p": float(joint.min()),
        "bootstrap_family_p": float(joint[chosen]), "sign_family_p": float(sign_family[chosen]),
        "sign_blocks": k, "insufficient_history": k < 8, "flat_spread": bool(invalid[chosen]),
        "single_p": float(single[chosen]), "family_p": float(family[chosen]),
        "best_trial_family_p": float(family.min()),
    }


def _with_returns(p, returns):
    """Rebuild prices from changed close-to-close returns, keeping intraday shape and dollars."""
    close = p.close[0] * np.cumprod(1 + returns, axis=0)
    k = close / p.raw_close
    return replace(p, close=close, raw_close=close, open=p.open*k, high=p.high*k, low=p.low*k,
                   volume=p.volume/k)


def joint_decline(p, radar, t):
    """Every risky fund and government bonds fall together for 15 sessions."""
    r = p.returns()
    r[t:t+15] = -.012
    r[t:t+15, p.idx("IEF")] = r[t:t+15, p.idx("TIP")] = -.005
    r[t:t+15, p.idx("BIL")] = 0.
    return _with_returns(p, r), radar


def false_panic(p, radar, t):
    """A 7% one-day stock fall and volatility alarm, fully recovered within a week."""
    r, vix = p.returns(), radar.vix.copy()
    funds = [p.idx(s) for s in OFFENSIVE if s != "GLD"]
    r[t:t+7, funds] = 0.
    r[t, funds] = -.07
    r[t+3:t+6, funds] = .93 ** (-1/3) - 1
    vix[t:t+3] = 1.2 * radar.vix3m[t:t+3]
    return _with_returns(p, r), VolatilityRadarPanel(p.dates, vix, radar.vix3m)


def missing_quotes(p, share, seed=0):
    """Random absent bars. Signals see the last price and the ledger cannot trade."""
    gone = np.random.default_rng(seed).random(p.close.shape) < share
    gone[0] = False
    bars = {k: getattr(p, k).copy() for k in ("close", "raw_close", "open", "high", "low")}
    for t in range(1, p.n_days):
        j = gone[t]
        bars["close"][t, j] = bars["close"][t-1, j]
        for k in ("open", "high", "low", "raw_close"):
            bars[k][t, j] = bars["raw_close"][t-1, j]
    volume = np.where(gone, 0., p.volume)
    return replace(p, **bars, volume=volume, observed=~gone)


def _stress(job):
    kind, value = job
    p, radar, rule, setup = _LAB.p, _LAB.radar, Rule(), Setup()
    if kind in ("cost", "delay", "capital"):
        setup = replace(setup, **{kind: value})
    elif kind == "offset":
        rule = replace(rule, offset=value)
    elif kind == "without":
        rule = replace(rule, exclude=value)
    elif kind == "missing":
        p = missing_quotes(p, value)
    elif kind.startswith("shuffle"):
        months = int(kind.split("_")[1])
        p, radar = permute_blocks(p, radar, block=months, months=True, seed=value)
    elif kind in ("joint_decline", "false_panic"):
        # Compare the same 63 sessions using the exposure matched on unshocked history.
        q, v = {"joint_decline": joint_decline, "false_panic": false_panic}[kind](p, radar, value)
        clean = replay(p, rule_targets(p, radar, rule))
        f = _LAB.versus(clean)[1]
        k = slice(value - WARMUP, value - WARMUP + 63)
        books = [replay(q, w)[k] for w in (rule_targets(q, v, rule), mix(q, SPY=f, BIL=1-f))]
        a, b = (float(np.prod(1 + x) - 1) for x in books)
        return job, {"strategy": a, "matched": b, "gain": a - b}
    lab = _LAB if p is _LAB.p else Lab(p, radar)
    return job, lab.compare(replay(p, rule_targets(p, radar, rule), setup), setup)[0]["gain"]


def stress_jobs(p, paths):
    shocks = range(WARMUP + 126, p.n_days - 63, 504)
    return ([("cost", x) for x in (2., 3.)] + [("delay", x) for x in (2, 3, 6)]
            + [("capital", x) for x in (1e6, 1e8)] + [("offset", x) for x in range(3, 21, 3)]
            + [("without", x) for x in OFFENSIVE] + [("missing", x) for x in (.01, .05)]
            + [(k, t) for k in ("joint_decline", "false_panic") for t in shocks]
            + [(f"shuffle_{m}_months", s) for m in (3, 12) for s in range(paths)])


def neighbours():
    """Settings one step away from the current model on each axis of the grid."""
    c = Rule()
    return ([replace(c, lookbacks=x) for x in LOOKBACKS if x != c.lookbacks]
            + [replace(c, every=x) for x in CADENCES if x != c.every]
            + [replace(c, top_n=x) for x in SLOTS if x != c.top_n])


def decide(card: dict) -> dict:
    """Paper trading needs every gate. Failing a core gate rejects the claimed advantage."""
    failed = [k for k, v in card.items() if not v["pass"]]
    core = {"net_return", "double_cost", "tail_risk"}
    verdict = "PAPER_TRADE" if not failed else "REJECT" if core & set(failed) else "UNPROVEN"
    return {"verdict": verdict, "failed": failed}


def scorecard(main, double, wf, neighbour_gains, stats) -> dict:
    g, s = main["gain"], main["strategy"]
    share = float(np.mean([x > 0 for x in neighbour_gains]))
    w = wf["selected"]
    beat = w["strategy"]["cagr"] - w["matched"]["cagr"]
    def row(value, ok):
        return {"value": value, "pass": bool(ok)}
    return {
        "net_return": row(g["cagr"], g["cagr"] > 0),
        "drawdown": row(s["drawdown"], s["drawdown"] > GATES["max_drawdown"] and g["drawdown"] >= 0),
        "sharpe_gain": row(g["sharpe"], g["sharpe"] >= GATES["min_sharpe_gain"]),
        "walk_forward": row([w["window_share"], beat],
                            w["window_share"] >= GATES["min_window_share"] and beat > 0),
        "double_cost": row(double["cagr"], double["cagr"] > 0),
        "stability": row(share, share >= GATES["min_neighbour_share"]),
        "tail_risk": row(g["tail"], g["tail"] > 0),
        "search_adjusted_p": row(stats["family_p"], stats["family_p"] <= GATES["max_family_p"]),
    }


def study(p, radar, *, workers=1, paths=20) -> dict:
    lab = Lab(p, radar)
    stocks, bills = lab.base(Setup())
    rules = list(dict.fromkeys(component_rules() + setting_rules()))
    trials = _pool(_trial, rules, lab, workers)
    returns = {rule: r for rule, r, _, _ in trials}
    results = {rule: x for rule, _, _, x in trials}
    matched = [m for _, _, m, _ in trials]
    mine = rules.index(Rule())
    r, m, main = returns[Rule()], matched[mine], results[Rule()]

    books = {"rotation": r, "risk_matched": m, "stocks": stocks, "bills": bills,
             "stocks80_bills20": replay(p, mix(p, SPY=.8, BIL=.2)),
             "stocks60_bills40": replay(p, mix(p, SPY=.6, BIL=.4)),
             "stocks60_bonds30_gold10": replay(p, mix(p, SPY=.6, IEF=.3, GLD=.1)),
             "moving_average_200": replay(p, moving_average(p))}
    years = np.array([d[:4] for d in lab.dates])
    sideways = np.isin(years, [y for y in sorted(set(years)) if (years == y).sum() > 240
                               and abs(np.prod(1 + stocks[years == y]) - 1) <= .05])
    periods = {k: (lab.dates >= a) & (lab.dates <= b) for k, (a, b) in ENVIRONMENTS.items()}
    periods["sideways_years"] = sideways
    environments = {k: {name: {q: measures(x[rows], bills[rows])[q] for q in ("total", "drawdown")}
                        for name, x in books.items()}
                    for k, rows in periods.items() if rows.sum() > 1}

    stress = _pool(_stress, stress_jobs(p, paths), lab, workers)
    single, grouped = {}, {}
    for (kind, value), gain in stress:
        if kind.startswith("shuffle") or kind in ("joint_decline", "false_panic", "offset"):
            grouped.setdefault(kind, []).append(gain)
        else:
            single[f"{kind}_{value:g}" if not isinstance(value, str) else f"{kind}_{value}"] = gain
    for kind, rows in grouped.items():
        keys = ("strategy", "matched", "gain") if "gain" in rows[0] else ("cagr", "sharpe", "drawdown", "tail")
        single[kind] = {k: float(np.median([x[k] for x in rows])) for k in keys}
        single[kind].update(cases=len(rows), wins=int(sum(x["gain" if "gain" in x else "cagr"] > 0 for x in rows)))
    drop = [np.delete(x, np.argsort(x)[-5:]) for x in (r, m)]
    a, b = (float(np.prod(1 + x) ** (YEAR / len(x)) - 1) for x in drop)
    single["without_own_best_5_days"] = {"cagr": a - b}

    wf = walk_forward(lab, returns)
    stats = family_test(list(returns.values()), matched, mine)
    near = [results[x]["gain"]["cagr"] for x in neighbours()]
    card = scorecard(main, single["cost_2"], wf, near, stats)
    return {
        "protocol": PROTOCOL, "gates": GATES, "sessions": len(r),
        "period": [str(lab.dates[0]), str(lab.dates[-1])],
        "benchmarks": {k: measures(x, bills) for k, x in books.items()},
        "risk_matched_stock_share": main["stock_share"], "gain": main["gain"],
        "sideways_years": sorted(set(years[sideways].tolist())), "environments": environments,
        "components": component_effects({x: results[x] for x in component_rules()}),
        "equal_weight": results[Rule(**dict.fromkeys(COMPONENTS, False))],
        "settings": [{"lookbacks": x.lookbacks, "every": x.every, "top_n": x.top_n,
                      **results[x]["gain"]} for x in setting_rules()],
        "walk_forward": wf, "stress": single, "statistics": stats,
        "trials": [{**asdict(x), **results[x]["gain"]} for x in rules],
        "scorecard": card, **decide(card),
    }


def record(report: dict, folder: Path) -> Path:
    """Write once under the content hash and append one line to the experiment registry."""
    body = json.dumps(report, indent=2, allow_nan=False, sort_keys=True)
    digest = hashlib.sha256(body.encode()).hexdigest()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{report['protocol']}-{digest[:12]}.json"
    if not path.exists():
        path.write_text(body, encoding="utf-8")
        line = {k: report.get(k) for k in ("protocol", "code", "inputs", "period", "verdict", "failed")}
        with (folder / "registry.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({**line, "report": path.name, "sha256": digest}) + "\n")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data/real_spot/extended_usa"))
    parser.add_argument("--output", type=Path, default=Path("data/derived/strategy_lab"))
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--paths", type=int, default=20)
    args = parser.parse_args()
    p, radar, hashes = load_us(args.root, START, LOCK)
    report = study(p, radar, workers=args.workers, paths=args.paths)
    folder = Path(__file__).parent
    report["code"] = {n: hashlib.sha256((folder / n).read_bytes()).hexdigest() for n in
                      ("strategy_lab.py", "spot_replay.py", "rotation_audit.py", "reality_engine.py")}
    report["inputs"] = hashes
    path = record(report, args.output)
    print(json.dumps({"report": str(path), "verdict": report["verdict"], "failed": report["failed"],
                      "scorecard": report["scorecard"]}, indent=2))


if __name__ == "__main__":
    main()
