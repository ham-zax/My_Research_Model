"""Local experiment registry for trusted, single-file Python strategies. See README."""
import argparse
import ast
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import tempfile
from types import MappingProxyType
from uuid import uuid4

import numpy as np

from .real_backtest import compute_metrics
from .reality_engine import FrictionConfig
from .spot_replay import build_spot_universe, run_spot_replay
from .strategy_lab import LOCK, family_test, stock_share

# Tracked by Git, so deleting or switching the local store cannot erase past attempts.
HISTORY = Path(__file__).parents[2]/"experiments/agent_lab/history.jsonl"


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


def validate(p, rows):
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
    history, series = [], {s: [] for s in symbols}
    previous = None
    for row in rows:
        d = date.fromisoformat(row["date"])
        if (d.isoformat() != row["date"] or previous and
                (d <= previous or (p["year"] == 365 and (d-previous).days != 1))):
            raise ValueError("unordered, duplicate or missing date")
        previous = d
        if row["date"] > LOCK:
            raise ValueError(f"prices after {LOCK} are reserved for the owner's final confirmation")
        if set(row["bars"]) != set(symbols):
            raise ValueError(f"incomplete universe at {d}")
        bars = {}
        for s, values in row["bars"].items():
            if not isinstance(values, list) or not all(type(v) in (float, int) for v in values):
                raise ValueError("expected numeric OHLCV array")
            bar = Bar(*values)
            if bar.volume <= 0:
                raise ValueError(f"non-trading bar at {d}")
            bars[s] = bar
            series[s].append(dict(date=str(d), **vars(bar)))
        features = row.get("features", {})
        if not all(type(v) in (int, float) for v in features.values()):
            raise ValueError("features must be numeric and known by the close")
        history.append(Day(str(d), MappingProxyType(bars), MappingProxyType(features)))
    dates = tuple(h.date for h in history)
    fit, cal, end = [dates.index(p[k]) + 1 for k in ("fit_end", "calibration_end", "evaluation_end")]
    if (end != len(rows) or min(cal-fit, end-cal) < max(21, p["delay"]+1)
            or end-cal < 2*p["block"]):
        raise ValueError("require ordered, disjoint splits, complete end and enough sessions")
    return tuple(history), build_spot_universe(dates, series), fit, cal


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
                sharpe_gain=strategy["metrics"]["sharpe"]-reference["metrics"]["sharpe"],
                excess_growth=growth(scored, p["year"])-growth(reference["returns"], p["year"]))


def evaluate(protocol, data, source, spec):
    p = protocol
    history, u, fit, cal = validate(p, parse(data))
    code = compile(source, "<frozen idea>", "exec")

    def policy(params):
        # Fresh state for each trial, split and cost scenario.
        namespace = {"__name__": "idea"}
        exec(code, namespace)
        return namespace["fit"](history[:fit], parse(encode(params)), p["seed"])

    def hold(weights, start):
        def decide(days, account):
            return weights if (len(days)-start) % p["rebalance"] == 0 else None
        return decide

    trials = spec["trials"]
    safe = (simulate(p, history, u, fit, cal, hold({p["safe"]: 1.}, fit), 1)["returns"]
            if p["safe"] else np.zeros(cal-fit))
    scores = []
    for params in trials:
        book = simulate(p, history, u, fit, cal, policy(params), 1)
        book["metrics"].pop("sortino", None)
        book["metrics"]["sharpe"] = excess_sharpe(book["returns"], safe, p["year"])
        scores.append(book["metrics"])
    chosen = max(range(len(scores)), key=lambda i: scores[i][p["selection"]])
    results = {}
    for scale in (1, 2):
        def score(decide):
            return simulate(p, history, u, cal, len(history), decide, scale, True)

        results[str(scale)] = against_equal_risk(
            p, score(policy(trials[chosen])), lambda weights: score(hold(weights, cal)))
    return dict(calibration=scores, chosen=chosen, dates=u.panel.dates[cal:], evaluation=results)


def engine():
    folder = Path(__file__).parent
    names = ("agent_lab", "spot_replay", "real_data", "real_backtest", "reality_engine", "strategy_lab")
    return dict(python=platform.python_version(), numpy=np.__version__,
                files={k: digest((folder/f"{k}.py").read_bytes()) for k in names})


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


def attempt_record(manifest, key):
    """What was tried on which market and dates. The engine is excluded on purpose:
    rerunning one idea after an engine edit is not a new attempt, and old attempts still count."""
    lane, spec = manifest["lane"], manifest["spec"]
    p = lane["protocol"]
    return dict(event="declared", id=key, group=manifest["group"],
                attempt=digest(encode([p, lane["data"], manifest["idea"]])),
                author=spec["author"], name=spec["name"], hypothesis=spec["hypothesis"],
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
            and r["after"] < this["end"] and this["after"] < r["end"]}


def freeze(root, protocol, idea, history=HISTORY):
    config = parse(protocol.read_bytes())
    data = (protocol.parent/config.pop("data")).read_bytes()
    validate(config, parse(data))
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
            or not all(isinstance(t, dict) for t in spec["trials"])):
        raise ValueError("incomplete experiment declaration")
    lane = dict(protocol=config, data=digest(data), engine=engine())
    manifest = dict(lane=lane, group=digest(encode(lane)), idea=digest(source), spec=spec)
    key = digest(encode(manifest))
    remember(history, attempt_record(manifest, key))
    publish(root/"objects"/manifest["idea"], source)
    publish(root/"objects"/lane["data"], data)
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
            with time_limit(limit):
                report = evaluate(lane["protocol"], data, source, manifest["spec"])
            body = encode(report)
            if verify:
                if body != encode(read_result(folder)):
                    raise ValueError("replay differs from original")
            else:
                publish(folder/"report.json", body)
                publish(receipt, encode(dict(id=key, sha256=digest(body))))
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
                f"{name}_{cost}": report["evaluation"][k][name]
                for k, cost in (("1", "normal_cost"), ("2", "double_cost"))
                for name in ("excess_growth", "sharpe_gain")}))
        return report


def read_result(folder):
    receipt = parse((folder/"result.json").read_bytes())
    if receipt["id"] != folder.name:
        raise ValueError("wrong result id")
    return parse(checked(folder/"report.json", receipt["sha256"]))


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
        report = read_result(root/item["id"])
        result = report["evaluation"]["1"]
        pairs.append([result["scored_returns"], result["benchmark"]["returns"]])
        metrics = result["strategy"]["metrics"]
        item.update(chosen=report["chosen"], growth=metrics["cagr"], drawdown=metrics["max_drawdown"],
                    sharpe=metrics["sharpe"], gain=result["excess_growth"], sharpe_gain=result["sharpe_gain"],
                    double_gain=report["evaluation"]["2"]["excess_growth"])
    x = np.asarray(pairs)
    index = next(i for i, r in enumerate(done) if r["id"] == key)
    stats = family_test(x[:, 0], x[:, 1], index, block=p["block"], seed=p["seed"],
                        annualization=p["year"])
    # Finished ideas in this group are corrected jointly. Every other attempt on this market
    # has no comparable returns, so charge its full chance of a lucky pass (union bound).
    finished = {attempt_record(manifest_at(root, r["id"]), r["id"])["attempt"] for r in done}
    tried = attempts_like(root, history, attempt_record(manifest, key))
    others = len(tried-finished)
    return dict(protocol=p, entries=entries, selected_id=key, completed_finalists=stats,
                attempts_on_this_market=len(tried),
                adjusted_p=min(1., stats["family_p"]+others*stats["single_p"]),
                declared_trials=sum(r["trials"] for r in entries),
                warning="Exploratory. adjusted_p counts recorded attempts on overlapping symbols "
                        "and dates. It cannot see unrecorded searches or earlier studies.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, default=Path("data/agent_lab"))
    parser.add_argument("--history", type=Path, default=HISTORY)
    parser.add_argument("--limit", type=float, default=900, help="seconds allowed per run")
    commands = parser.add_subparsers(dest="action", required=True)
    register = commands.add_parser("freeze")
    register.add_argument("protocol", type=Path)
    register.add_argument("idea", type=Path)
    commands.add_parser("list")
    for name in ("run", "verify", "compare"):
        commands.add_parser(name).add_argument("id")
    args = parser.parse_args()
    root = args.store
    if args.action == "freeze":
        print(freeze(root, args.protocol, args.idea, args.history))
        return
    if args.action == "list":
        output = list(inventory(root))
    elif args.action == "compare":
        output = compare(root, args.id, args.history)
    else:
        report = run(root, args.id, verify=args.action == "verify",
                     history=args.history, limit=args.limit)
        output = dict(id=args.id, chosen=report["chosen"], report=str(root/args.id/"report.json"),
                      growth_gaps={k: v["excess_growth"] for k, v in report["evaluation"].items()})
    print(json.dumps(output, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
