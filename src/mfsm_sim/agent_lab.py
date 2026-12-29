"""Shared referee for spot trading ideas: explore freely, submit once, one verdict for all.

Ideas are trusted single-file Python strategies. See experiments/agent_lab/GUIDE.md."""
import argparse
import ast
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import signal
import subprocess
import tempfile
from types import MappingProxyType
from uuid import uuid4

import numpy as np

from . import lab_notes
from .real_backtest import compute_metrics
from .reality_engine import FrictionConfig
from .spot_replay import build_spot_universe, run_spot_replay
from .strategy_lab import LOCK, family_test, stock_share

# Tracked by Git, so deleting or switching the local store cannot erase past attempts.
HISTORY = Path(__file__).parents[2]/"experiments/agent_lab/history.jsonl"


# One pass mark for every idea and market. Changing it changes the engine fingerprint.
MAX_LUCK, MIN_NEARBY, WORSE_LOSS = .10, .60, 1.10
RUNS = dict(normal=(1, 0), double_cost=(2, 0), one_bar_late=(1, 1), five_bars_late=(1, 5))


class OutOfTime(BaseException):
    """Not an Exception, so a strategy's broad except clause cannot swallow it."""


@dataclass(frozen=True)
class Bar:
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class Day:
    date: str
    bars: MappingProxyType
    features: MappingProxyType
    records: MappingProxyType = MappingProxyType({})  # the idea's own data, new since last bar


@dataclass(frozen=True)
class Account:
    units: MappingProxyType
    cash: float


def encode(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def digest(body):
    return hashlib.sha256(body).hexdigest()


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def parse(body):
    obj = json.loads(body, object_pairs_hook=unique)
    encode(obj)  # reject NaN and infinities, including nested fields
    return obj


def moment(text):
    """When a bar closed or a record became public. A bare date means the end of that day."""
    at = datetime.fromisoformat(text)
    if text == at.date().isoformat():
        return at+timedelta(days=1)
    if at.tzinfo or text != at.isoformat(timespec="minutes"):
        raise ValueError(f"write dates as 2024-01-31 or 2024-01-31T16:00, not {text}")
    return at


def sealed(text):
    if moment(text) > moment(LOCK):
        raise ValueError(f"data after {LOCK} is reserved for the owner's final confirmation")


def frozen(x):
    if isinstance(x, dict):
        return MappingProxyType({k: frozen(v) for k, v in x.items()})
    return tuple(map(frozen, x)) if isinstance(x, list) else x


def validate(p, rows, records=None):
    fields = {"source", "kind", "symbols", "year", "fit_end", "calibration_end",
              "evaluation_end", "capital", "delay", "participation", "fee_bps",
              "spread_bps", "panic", "seed", "market", "safe", "rebalance", "selection", "block"}
    if set(p) != fields:
        raise ValueError(f"protocol keys differ: {set(p) ^ fields}")
    symbols = p["symbols"]
    if (not isinstance(symbols, list) or not symbols or len(set(symbols)) != len(symbols)
            or not all(isinstance(s, str) and s for s in symbols)
            or p["kind"] not in ("synthetic", "historical") or not p["source"]
            or p["selection"] not in ("sharpe", "total_return", "max_drawdown")):
        raise ValueError("invalid symbols, provenance or selection")
    if (any(type(p[k]) is not int or p[k] < 1 for k in ("delay", "year", "block", "rebalance"))
            or type(p["seed"]) is not int or p["seed"] < 0
            or not isinstance(p["market"], dict)
            or not 0 < p["participation"] <= 1 or p["capital"] <= 0
            or min(p["fee_bps"], p["spread_bps"], p["panic"]) < 0
            or not set(p["market"]) <= set(symbols)
            or any(x <= 0 for x in p["market"].values()) or abs(sum(p["market"].values())-1) > 1e-12
            or p["safe"] is not None and p["safe"] not in set(symbols)-set(p["market"])):
        raise ValueError("invalid protocol economics")
    always = set(p["market"]) | ({p["safe"]} if p["safe"] else set())
    step = timedelta(days=365)/p["year"] if p["year"] % 365 == 0 else None
    pending = {name: sorted(items, key=lambda r: moment(r["known"]), reverse=True)
               for name, items in (records or {}).items()}
    for items in pending.values():
        if items:
            sealed(items[0]["known"])
    history, series, events = [], {s: [] for s in symbols}, {}
    previous = None
    for row in rows:
        day, at = row["date"], moment(row["date"])
        if previous and (at <= previous or step and at-previous != step):
            raise ValueError(f"unordered, duplicate or missing date at {day}")
        previous = at
        sealed(day)
        if set(row)-{"date", "bars", "features", "settlements"}:
            raise ValueError(f"unknown row fields at {day}")
        if not always <= set(row["bars"]) <= set(symbols):
            raise ValueError(f"unknown symbol, or no market/safe price, at {day}")
        for s, payout in row.get("settlements", {}).items():
            if s in events:
                raise ValueError(f"{s} settled twice")
            events[s] = (day, payout)
        bars = {}
        for s, values in row["bars"].items():
            if not isinstance(values, list) or not all(type(v) in (float, int) for v in values):
                raise ValueError("expected numeric OHLCV array")
            bar = Bar(*values)
            if bar.volume <= 0:
                raise ValueError(f"{s} did not trade at {day}: omit its bar")
            bars[s] = bar
            series[s].append(dict(date=day, **vars(bar)))
        features = row.get("features", {})
        if not all(type(v) in (int, float) for v in features.values()):
            raise ValueError("features must be numeric and known by the close")
        news = {}
        for name, items in pending.items():
            fresh = []
            while items and moment(items[-1]["known"]) <= at:
                fresh.append(frozen(items.pop()))
            news[name] = tuple(fresh)
        history.append(Day(day, MappingProxyType(bars), MappingProxyType(features),
                           MappingProxyType(news)))
    dates = tuple(h.date for h in history)
    for s, bars in series.items():
        if not bars or bars[-1]["date"] != dates[-1] and s not in events:
            raise ValueError(f"{s} stops trading: give its cash settlement, zero if worthless")
    fit, cal, end = [dates.index(p[k]) + 1 for k in ("fit_end", "calibration_end", "evaluation_end")]
    if (end != len(rows) or min(cal-fit, end-cal) < max(21, p["delay"]+6)
            or end-cal < 8*p["block"]):
        raise ValueError("require ordered, disjoint splits, complete end and enough sessions")
    return tuple(history), build_spot_universe(dates, series, settlements=events), fit, cal


def simulate(p, history, u, start, stop, decide, scale, trace=False):
    symbols = p["symbols"]
    n = len(history)
    orders = []

    def decision(i, units, cash):
        if i < start-1 or i+p["delay"] >= stop:
            return None
        account = Account(MappingProxyType(dict(zip(symbols, units.tolist()))), cash)
        order = decide(history[:i+1], account)
        if order is None:
            return None
        if not isinstance(order, dict) or not set(order) <= set(symbols):
            raise ValueError("return a target dict with known symbols or None")
        unquoted = [s for s, x in order.items() if x and s not in history[i].bars]
        if unquoted:
            raise ValueError(f"no price for {unquoted} at {history[i].date}: "
                             "only target symbols in days[-1].bars")
        weights = [float(order.get(s, 0)) for s in symbols]
        if trace:
            orders.append([history[i].date, weights])
        return weights

    friction = FrictionConfig(scale*p["fee_bps"], scale*p["spread_bps"], p["panic"])
    cash = np.zeros((n, len(symbols)+1))
    cash[:, -1] = 1.
    book = run_spot_replay(u, cash, decision=decision, initial_cash=p["capital"],
                           participation=p["participation"], delay=p["delay"],
                           trading_days_per_year=p["year"], friction=friction)
    ix = slice(start, stop)
    returns = book.daily_returns[ix]
    volume = (abs(book.fills[ix])*u.panel.open[ix]).sum(axis=1)
    metrics = compute_metrics(book.dates[ix], returns, volume/book.equity[start-1:stop-1],
                              book.cash[ix]/book.equity[ix], p["year"])
    metrics.update(book.execution_summary(start), fills=int(np.count_nonzero(book.fills[ix])),
                   unfilled=int(np.sum((book.requested[ix] != 0) & (book.fills[ix] == 0))),
                   peak_exposure=float(np.max(1-book.cash[ix]/book.equity[ix])))
    result = dict(metrics=metrics, returns=returns.tolist())
    if trace:
        result.update(orders=orders, fees=book.fees[ix].tolist(),
                      requested_units=book.requested[ix].tolist(), equity=book.equity[ix].tolist(),
                      filled_units=book.fills[ix].tolist(), cash=book.cash[ix].tolist())
    return result


def excess_sharpe(returns, safe, year):
    x = np.asarray(returns)-safe
    sd = x.std(ddof=1)
    return float(x.mean()/sd*year**.5) if sd > 1e-12 else 0.


def growth(returns, year):
    return float(np.prod(1+np.asarray(returns))**(year/len(returns))-1)


def drawdown(returns):
    curve = np.cumprod(np.r_[1., 1+np.asarray(returns)])
    return float((curve/np.maximum.accumulate(curve)).min()-1)


def against_equal_risk(p, strategy, replay):
    """Compare at equal volatility, so taking or avoiding market risk is not scored as skill.

    A calmer strategy faces a market/safe mix with its volatility. Leverage is forbidden, so a
    wilder one is instead diluted with the safe asset down to the market's volatility.
    Shares use the whole scored period. This is a yardstick, not a tradable rival.
    """
    safe = np.asarray(replay({p["safe"]: 1.})["returns"]) if p["safe"] else np.zeros(
        len(strategy["returns"]))
    own, market = np.asarray(strategy["returns"]), np.asarray(replay(p["market"])["returns"])
    share = stock_share(own, market, safe)
    kept = stock_share(market, own, safe)
    mix = {s: share*x for s, x in p["market"].items()}
    if p["safe"]:
        mix[p["safe"]] = 1-share
    reference = replay(mix)
    scored = kept*own+(1-kept)*safe
    for book in (strategy, reference):
        book["metrics"].pop("sortino", None)  # ignores the safe return
        book["metrics"]["sharpe"] = excess_sharpe(book["returns"], safe, p["year"])
    return dict(strategy=strategy, benchmark=reference, market_share=share, strategy_share=kept,
                scored_returns=scored.tolist(),
                scored_drawdown=drawdown(scored), benchmark_drawdown=drawdown(reference["returns"]),
                sharpe_gain=strategy["metrics"]["sharpe"]-reference["metrics"]["sharpe"],
                excess_growth=growth(scored, p["year"])-growth(reference["returns"], p["year"]))


def hold(p, weights, start):
    def decide(days, account):
        return weights if (len(days)-start) % p["rebalance"] == 0 else None
    return decide


def scorecard(p, history, u, start, stop, fresh, runs=tuple(RUNS)):
    """The same examination for practice and for the final period."""
    card = {}
    for name in runs:
        scale, late = RUNS[name]
        setup = dict(p, delay=p["delay"]+late)

        def replay(decide):
            return simulate(setup, history, u, start, stop, decide, scale, late == 0)

        card[name] = against_equal_risk(p, replay(fresh()), lambda w: replay(hold(p, w, start)))
    base = card["normal"]
    a, b = np.asarray(base["scored_returns"]), np.asarray(base["benchmark"]["returns"])
    half = len(a)//2
    years = {}
    for i, day in enumerate(history[start:stop]):
        years.setdefault(day.date[:4], []).append(i)
    base.update(
        halves=[growth(a[i], p["year"])-growth(b[i], p["year"])
                for i in (slice(half), slice(half, None))],
        years={y: float(np.prod(1+a[i])-np.prod(1+b[i])) for y, i in years.items()},
        without_best_5_bars=float(np.sort(a-b)[:-5].mean()*p["year"]))
    return card


class Examination:
    def __init__(self, protocol, data, source, spec, records=None):
        self.p, self.trials = protocol, spec["trials"]
        self.history, self.u, self.fit, self.cal = validate(
            protocol, parse(data), {k: parse(v) for k, v in (records or {}).items()})
        self.code = compile(source, "<frozen idea>", "exec")

    def policy(self, params):
        # Fresh state for each trial, split and scenario. Seeding covers careless global use.
        random.seed(self.p["seed"])
        np.random.seed(self.p["seed"] % 2**32)
        namespace = {"__name__": "idea"}
        exec(self.code, namespace)
        return namespace["fit"](self.history[:self.fit], parse(encode(params)), self.p["seed"])

    def calibrate(self):
        p, window = self.p, (self.history, self.u, self.fit, self.cal)
        safe = (simulate(p, *window, hold(p, {p["safe"]: 1.}, self.fit), 1)["returns"]
                if p["safe"] else np.zeros(self.cal-self.fit))
        scores = []
        for params in self.trials:
            book = simulate(p, *window, self.policy(params), 1)
            book["metrics"].pop("sortino", None)
            book["metrics"]["sharpe"] = excess_sharpe(book["returns"], safe, p["year"])
            scores.append(book["metrics"])
        return scores, max(range(len(scores)), key=lambda i: scores[i][p["selection"]])

    def practice(self):
        """Every trial on the calibration period. The final period is never scored."""
        chosen = self.calibrate()[1]
        cards = [scorecard(self.p, self.history, self.u, self.fit, self.cal,
                           lambda: self.policy(t)) for t in self.trials]
        return dict(period=[self.history[self.fit].date, self.history[self.cal-1].date],
                    would_submit=chosen, trials=[dict(params=t, **summary(c))
                                                 for t, c in zip(self.trials, cards)])

    def final(self):
        scores, chosen = self.calibrate()
        window = self.history, self.u, self.cal, len(self.history)
        card = scorecard(self.p, *window, lambda: self.policy(self.trials[chosen]))
        # How many of the other declared settings also win? Never reveal which ones.
        others = [t for i, t in enumerate(self.trials) if i != chosen]
        others = others[::max(1, -(-len(others)//6))]
        wins = [scorecard(self.p, *window, lambda: self.policy(t), ("normal",))["normal"][
            "excess_growth"] > 0 for t in others]
        return dict(calibration=scores, chosen=chosen, dates=self.u.panel.dates[self.cal:],
                    evaluation=card, nearby=dict(tested=len(wins), won=sum(wins)))


def evaluate(protocol, data, source, spec, records=None):
    return Examination(protocol, data, source, spec, records).final()


def summary(card):
    base = card["normal"]
    m = base["strategy"]["metrics"]
    return dict(growth=m["cagr"], worst_loss=m["max_drawdown"], sharpe=m["sharpe"],
                fills=m["fills"], invested=1-m["avg_cash_weight"],
                market_share=base["market_share"],
                gain={name: run["excess_growth"] for name, run in card.items()},
                gain_by_half=base["halves"], gain_by_year=base["years"],
                gain_without_best_5_bars=base["without_best_5_bars"])


def verdict(report, luck):
    """Fixed gates. The first two are essential. A pass earns forward testing, never money."""
    e, nearby = report["evaluation"], report["nearby"]
    base = e["normal"]
    gates = {
        "beats an equal-risk mix": base["excess_growth"] > 0,
        "still ahead at double costs": e["double_cost"]["excess_growth"] > 0,
        "still ahead one bar late": e["one_bar_late"]["excess_growth"] > 0,
        "worst loss close to the mix or better":
            base["scored_drawdown"] >= WORSE_LOSS*base["benchmark_drawdown"],
        "ahead without its best 5 bars": base["without_best_5_bars"] > 0,
        "nearby settings also win": nearby["won"] >= MIN_NEARBY*nearby["tested"],
        "unlikely to be luck after all attempts": luck <= MAX_LUCK}
    failed = [name for name, ok in gates.items() if not ok]
    essential = list(gates)[:2]
    label = ("CANDIDATE" if not failed else
             "REJECTED" if set(failed) & set(essential) else "UNPROVEN")
    return dict(verdict=label, failed=failed, passed=[g for g in gates if g not in failed])


def fingerprint():
    folder = Path(__file__).parent
    names = ("agent_lab", "spot_replay", "real_data", "real_backtest", "reality_engine", "strategy_lab")
    return dict(python=platform.python_version(), numpy=np.__version__,
                files={k: digest((folder/f"{k}.py").read_bytes()) for k in names})


# Taken once at startup: another agent may edit these files while this process runs.
ENGINE = fingerprint()


def engine():
    return ENGINE


def publish(path, body):
    """Link a complete file exactly once, including under concurrent writers."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
            try:
                os.link(temp, path)
            except FileExistsError:
                if path.read_bytes() != body:
                    raise ValueError(f"conflicting artifact: {path}")
        finally:
            temp.unlink(missing_ok=True)


def checked(path, expected):
    body = path.read_bytes()
    if digest(body) != expected:
        raise ValueError(f"artifact hash mismatch: {path}")
    return body


def attempt_digest(protocol, data, idea, records):
    return digest(encode([protocol, data, idea, records]))


def attempt_record(manifest, key):
    """What was tried on which market and dates. The engine is excluded on purpose:
    rerunning one idea after an engine edit is not a new attempt, and old attempts still count."""
    lane, spec = manifest["lane"], manifest["spec"]
    p = lane["protocol"]
    return dict(event="declared", id=key, group=manifest["group"],
                attempt=attempt_digest(p, lane["data"], manifest["idea"], manifest.get("records", {})),
                author=spec["author"], name=spec["name"], hypothesis=spec["hypothesis"],
                reject_if=spec["reject_if"],
                kind=p["kind"], symbols=p["symbols"], after=p["calibration_end"],
                end=p["evaluation_end"], trials=len(spec["trials"]))


def remember(history, record):
    """Append once to the tracked history. Invented-data runs are software checks, so skip them."""
    if record["kind"] == "synthetic":
        return
    history.parent.mkdir(parents=True, exist_ok=True)
    line = encode(record)+b"\n"
    with history.open("a+b") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        if line not in f.readlines():
            f.write(line)
            f.flush()
            os.fsync(f.fileno())


def attempts_like(root, history, this):
    """Every distinct attempt, finished or not, on shared symbols and overlapping scored dates."""
    records = [attempt_record(manifest_at(root, f.parent.name), f.parent.name)
               for f in root.glob("*/manifest.json")]
    if history.exists():
        records += [r for r in map(parse, history.read_bytes().splitlines())
                    if r["event"] == "declared"]
    return {r["attempt"] for r in records if r["kind"] == this["kind"]
            and set(r["symbols"]) & set(this["symbols"])
            and moment(r["after"]) < moment(this["end"])
            and moment(this["after"]) < moment(r["end"])}


def read_idea(protocol, idea):
    config = parse(protocol.read_bytes())
    data = (protocol.parent/config.pop("data")).read_bytes()
    source = idea.read_bytes()
    specs = [ast.literal_eval(node.value) for node in ast.parse(source).body
             if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "SPEC"
                                                     for t in node.targets)]
    if len(specs) != 1:
        raise ValueError("declare one literal SPEC")
    spec = specs[0]
    if (not all(isinstance(spec.get(k), str) and spec[k].strip()
                for k in ("author", "name", "hypothesis", "reject_if"))
            or not isinstance(spec.get("trials"), list) or not spec["trials"]
            or not all(isinstance(t, dict) for t in spec["trials"])
            or not isinstance(spec.get("data", {}), dict)):
        raise ValueError("incomplete experiment declaration")
    records = {name: (idea.parent/path).read_bytes() for name, path in spec.get("data", {}).items()}
    return config, data, source, spec, records


def explore(protocol, idea, limit=900):
    """Practice on the calibration period. Unlimited, unrecorded, final period untouched."""
    with time_limit(limit):
        return Examination(*read_idea(protocol, idea)).practice()


def freeze(root, protocol, idea, history=HISTORY):
    config, data, source, spec, records = read_idea(protocol, idea)
    validate(config, parse(data), {k: parse(v) for k, v in records.items()})
    lane = dict(protocol=config, data=digest(data), engine=engine())
    manifest = dict(lane=lane, group=digest(encode(lane)), idea=digest(source), spec=spec,
                    records={k: digest(v) for k, v in records.items()})
    key = digest(encode(manifest))
    remember(history, attempt_record(manifest, key))
    for body in (source, data, *records.values()):
        publish(root/"objects"/digest(body), body)
    publish(root/key/"manifest.json", encode(manifest))
    return key


def manifest_at(root, key):
    if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError("expected full experiment id")
    return parse(checked(root/key/"manifest.json", key))


@contextmanager
def time_limit(seconds):
    def stop(*_):
        raise OutOfTime(f"stopped after {seconds} seconds")

    previous = signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def run(root, key, verify=False, history=HISTORY, limit=900):
    manifest = manifest_at(root, key)
    declared = attempt_record(manifest, key)
    remember(history, declared)
    lane = manifest["lane"]
    folder = root/key
    # Serialize heavy jobs sharing this store on the small research host.
    with (root/"run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        receipt = folder/"result.json"
        if receipt.exists() and not verify:
            return read_result(folder)
        if verify and not receipt.exists():
            raise ValueError("no result to verify")
        attempt = folder/"attempts"/uuid4().hex
        metadata = dict(start=datetime.now(timezone.utc).isoformat(), verify=verify,
                        git=subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                           text=True).stdout.strip())
        publish(attempt/"start.json", encode(metadata))
        try:
            if lane["engine"] != engine():
                raise ValueError("engine changed since freeze")
            data = checked(root/"objects"/lane["data"], lane["data"])
            source = checked(root/"objects"/manifest["idea"], manifest["idea"])
            records = {k: checked(root/"objects"/v, v) for k, v in manifest["records"].items()}
            with time_limit(limit):
                report = evaluate(lane["protocol"], data, source, manifest["spec"], records)
            body = encode(report)
            if verify:
                if body != encode(read_result(folder)):
                    raise ValueError("replay differs from original")
            else:
                publish(folder/"report.json", body)
                small = encode(essentials(report))
                publish(folder/"essentials.json", small)
                publish(receipt, encode(dict(id=key, sha256=digest(body), essentials=digest(small))))
        except BaseException as error:
            publish(attempt/"failure.json", encode(dict(error=repr(error))))
            if not verify:
                remember(history, dict(event="failed", id=key, kind=declared["kind"],
                                       error=repr(error)[:300]))
            raise
        publish(attempt/"success.json", encode(dict(sha256=digest(body))))
        if not verify:
            remember(history, dict(event="finished", id=key, kind=declared["kind"],
                                   report=digest(body), **{
                f"gain_{name}": run["excess_growth"]
                for name, run in report["evaluation"].items()}))
        return report


def essentials(report):
    """The little that comparing with rivals needs, so large searches stay fast."""
    e = report["evaluation"]["normal"]
    m = e["strategy"]["metrics"]
    return dict(pair=[e["scored_returns"], e["benchmark"]["returns"]], chosen=report["chosen"],
                growth=m["cagr"], drawdown=m["max_drawdown"], sharpe=m["sharpe"],
                gain=e["excess_growth"], sharpe_gain=e["sharpe_gain"],
                double_gain=report["evaluation"]["double_cost"]["excess_growth"])


def read_result(folder, small=False):
    receipt = parse((folder/"result.json").read_bytes())
    if receipt["id"] != folder.name:
        raise ValueError("wrong result id")
    if small:
        return json.loads(checked(folder/"essentials.json", receipt["essentials"]))
    return json.loads(checked(folder/"report.json", receipt["sha256"]))


def inventory(root):
    for path in sorted(root.glob("*/manifest.json")):
        folder = path.parent
        key = folder.name
        m = manifest_at(root, key)
        attempts = list(folder.glob("attempts/*/start.json"))
        yield dict(id=key, group=m["group"], name=m["spec"]["name"], author=m["spec"]["author"],
                   kind=m["lane"]["protocol"]["kind"], trials=len(m["spec"]["trials"]),
                   attempts=len(attempts),
                   failures=len(list(folder.glob("attempts/*/failure.json"))),
                   complete=(folder/"result.json").exists())


def compare(root, key, history=HISTORY):
    manifest = manifest_at(root, key)
    p = manifest["lane"]["protocol"]
    if engine() != manifest["lane"]["engine"]:
        raise ValueError("restore the frozen engine before recalculating statistics")
    entries = [r for r in inventory(root) if r["group"] == manifest["group"]]
    done = [r for r in entries if r["complete"]]
    if not any(r["id"] == key for r in done):
        raise ValueError("run this experiment first")
    pairs = []
    for item in done:
        result = read_result(root/item["id"], small=True)
        pairs.append(result.pop("pair"))
        item.update(result)
    x = np.asarray(pairs)
    index = next(i for i, r in enumerate(done) if r["id"] == key)
    # Finished ideas in this group are corrected jointly. Every other attempt on this market
    # has no comparable returns, so charge its full chance of a lucky pass (union bound).
    finished = {attempt_record(manifest_at(root, r["id"]), r["id"])["attempt"] for r in done}
    tried = attempts_like(root, history, attempt_record(manifest, key))
    others = len(tried-finished)
    test = dict(block=p["block"], seed=p["seed"], annualization=p["year"])
    stats = family_test(x[:, 0], x[:, 1], index, **test)
    luck = stats["family_p"]
    if others:
        # Resample one idea more finely as attempts grow, so a strong one can still pass.
        alone = family_test(x[index:index+1, 0], x[index:index+1, 1], 0,
                            draws=max(1999, 100*others-1), **test)
        luck = min(1., luck+others*alone["single_p"])
    low, high = stats["interval_95"]
    report = read_result(root/key)
    result = verdict(report, luck)
    if p["kind"] == "synthetic":
        result["verdict"] += " (invented data, software check only)"
    return dict(**result, id=key, name=manifest["spec"]["name"], chance_of_luck=luck,
                attempts_on_this_market=len(tried), final_period=[report["dates"][0], report["dates"][-1]],
                **summary(report["evaluation"]), nearby=report["nearby"],
                # A real gain this big is noticed about 80% of the time by a first attempt.
                # The 2.5 standard errors were measured on simulated returns, see log #029.
                smallest_gain_we_could_notice=2.5*(high-low)/3.92,
                statistics=stats, entries=entries,
                warning="Counts recorded attempts on overlapping symbols and dates only. It cannot "
                        "see unrecorded searches or studies made before this lab.")


def drop(protocol, idea, why, history=HISTORY):
    """Leave a note about an idea given up during practice. It does not count as an attempt."""
    p, _, source, spec, _ = read_idea(protocol, idea)
    if p["kind"] == "synthetic" or not why.strip():
        raise ValueError("needs a real market and a reason")
    note = dict(event="dropped", idea=digest(source), why=" ".join(why.split()), kind=p["kind"],
                after=p["calibration_end"], end=p["evaluation_end"],
                **{k: spec[k] for k in ("name", "author", "hypothesis")})
    remember(history, note)
    return note


def log_result(root, key, why, papers, following, history=HISTORY, log=lab_notes.LOG):
    """Write the research log entry, then say what still has to be committed."""
    folder = root/key
    report = read_result(folder) if (folder/"result.json").exists() else None
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                            text=True).stdout.strip()
    title = lab_notes.write_up(history, log, key, report, why, papers, following, commit)
    output = dict(entry=title, commit=[str(log), str(history)])
    if (folder/"manifest.json").exists():
        wanted = manifest_at(root, key)["idea"]
        saved = [f for f in history.parent.glob("*.py") if digest(f.read_bytes()) == wanted]
        if saved:
            output["commit"].append(str(saved[0]))
        else:
            output["warning"] = (f"no file beside the history matches the tested code. Save "
                                 f"{root/'objects'/wanted} there as a .py file and commit it")
    return output


def register(root, protocol, idea, history=HISTORY, log=lab_notes.LOG):
    """Freeze a new idea, provided its author has written up the earlier ones."""
    p, data, source, spec, records = read_idea(protocol, idea)
    lab_notes.refuse_debtors(history, log, spec["author"], attempt_digest(
        p, digest(data), digest(source), {k: digest(v) for k, v in records.items()}))
    return freeze(root, protocol, idea, history)


def submit(root, protocol, idea, history=HISTORY, limit=900, log=lab_notes.LOG):
    """The one look at the final period: register, run, judge and record."""
    key = register(root, protocol, idea, history, log)
    run(root, key, history=history, limit=limit)
    result = compare(root, key, history)
    if not (history.exists() and any(r["event"] == "judged" and r["id"] == key
                                     for r in map(parse, history.read_bytes().splitlines()))):
        remember(history, dict(event="judged", kind=manifest_at(root, key)["lane"]["protocol"]["kind"],
                               **{k: result[k] for k in ("id", "verdict", "failed", "chance_of_luck",
                                                         "attempts_on_this_market")}))
    return result


def sample(protocol, target):
    """Write only the exploration rows, for notebooks and research outside this tool."""
    config = parse(protocol.read_bytes())
    rows = parse((protocol.parent/config["data"]).read_bytes())
    end = moment(config["calibration_end"])
    rows = [r for r in rows if moment(r["date"]) <= end]
    publish(target, encode(rows))
    return dict(rows=len(rows), first=rows[0]["date"], last=rows[-1]["date"], file=str(target))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, default=Path("data/agent_lab"))
    parser.add_argument("--history", type=Path, default=HISTORY)
    parser.add_argument("--log", type=Path, default=lab_notes.LOG)
    parser.add_argument("--limit", type=float, default=900, help="seconds allowed per run")
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("explore", "submit", "freeze"):
        command = commands.add_parser(name)
        command.add_argument("protocol", type=Path)
        command.add_argument("idea", type=Path)
    command = commands.add_parser("sample")
    command.add_argument("protocol", type=Path)
    command.add_argument("target", type=Path)
    commands.add_parser("board")
    command = commands.add_parser("log", help="write up a submitted idea in the research log")
    command.add_argument("id")
    command.add_argument("--why", required=True, help="why it worked or failed, what was learned")
    command.add_argument("--papers", required=True, help="none, or each marked DEEP-DIVED or ABSTRACT")
    command.add_argument("--next", required=True, dest="following")
    command = commands.add_parser("drop", help="note an idea given up during practice")
    command.add_argument("protocol", type=Path)
    command.add_argument("idea", type=Path)
    command.add_argument("--why", required=True)
    for name in ("run", "verify", "verdict"):
        commands.add_parser(name).add_argument("id")
    a = parser.parse_args()
    if a.action == "explore":
        output = explore(a.protocol, a.idea, a.limit)
    elif a.action == "submit":
        output = submit(a.store, a.protocol, a.idea, a.history, a.limit, a.log)
    elif a.action == "freeze":
        output = dict(id=register(a.store, a.protocol, a.idea, a.history, a.log))
    elif a.action == "sample":
        output = sample(a.protocol, a.target)
    elif a.action == "board":
        output = lab_notes.board(a.history, a.log)
    elif a.action == "log":
        output = log_result(a.store, a.id, a.why, a.papers, a.following, a.history, a.log)
    elif a.action == "drop":
        output = drop(a.protocol, a.idea, a.why, a.history)
    elif a.action == "verdict":
        output = compare(a.store, a.id, a.history)
    else:
        report = run(a.store, a.id, a.action == "verify", a.history, a.limit)
        output = dict(id=a.id, report=str(a.store/a.id/"report.json"), identical=a.action == "verify",
                      **summary(report["evaluation"]))
    print(json.dumps(output, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
