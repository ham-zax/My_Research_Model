"""Local experiment registry for trusted, single-file Python strategies. See README."""
import argparse
import ast
from dataclasses import dataclass
from datetime import date, datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile
from types import MappingProxyType
from uuid import uuid4

import numpy as np

from .real_backtest import compute_metrics
from .reality_engine import FrictionConfig
from .spot_replay import build_spot_universe, run_spot_replay
from .strategy_lab import family_test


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
              "spread_bps", "panic", "seed", "benchmark", "rebalance", "selection", "block"}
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
            or not isinstance(p["benchmark"], dict)
            or not 0 < p["participation"] <= 1 or p["capital"] <= 0
            or min(p["fee_bps"], p["spread_bps"], p["panic"]) < 0
            or not set(p["benchmark"]) <= set(symbols)
            or any(x < 0 for x in p["benchmark"].values()) or sum(p["benchmark"].values()) > 1):
        raise ValueError("invalid protocol economics")
    history, series = [], {s: [] for s in symbols}
    previous = None
    for row in rows:
        d = date.fromisoformat(row["date"])
        if (d.isoformat() != row["date"] or previous and
                (d <= previous or (p["year"] == 365 and (d-previous).days != 1))):
            raise ValueError("unordered, duplicate or missing date")
        previous = d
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
    result = dict(metrics=metrics)
    if trace:
        result.update(returns=returns.tolist(), orders=orders, fees=book.fees[ix].tolist(),
                      requested_units=book.requested[ix].tolist(), equity=book.equity[ix].tolist(),
                      filled_units=book.fills[ix].tolist(), cash=book.cash[ix].tolist())
    return result


def evaluate(protocol, data, source, spec):
    p = protocol
    history, u, fit, cal = validate(p, parse(data))
    code = compile(source, "<frozen idea>", "exec")

    def policy(params):
        # Fresh state for each trial, split and cost scenario.
        namespace = {"__name__": "idea"}
        exec(code, namespace)
        return namespace["fit"](history[:fit], parse(encode(params)), p["seed"])

    trials = spec["trials"]
    scores = [simulate(p, history, u, fit, cal, policy(t), 1)["metrics"] for t in trials]
    chosen = max(range(len(scores)), key=lambda i: scores[i][p["selection"]])
    results = {}
    for scale in (1, 2):
        def benchmark(days, account):
            return p["benchmark"] if (len(days)-cal) % p["rebalance"] == 0 else None

        def score(decide):
            return simulate(p, history, u, cal, len(history), decide, scale, True)

        strategy = score(policy(trials[chosen]))
        reference = score(benchmark)
        results[str(scale)] = dict(strategy=strategy, benchmark=reference,
                                   excess_growth=strategy["metrics"]["cagr"]-reference["metrics"]["cagr"])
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


def freeze(root, protocol, idea):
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
    publish(root/"objects"/manifest["idea"], source)
    publish(root/"objects"/lane["data"], data)
    publish(root/key/"manifest.json", encode(manifest))
    return key


def manifest_at(root, key):
    if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError("expected full experiment id")
    return parse(checked(root/key/"manifest.json", key))


def run(root, key, verify=False):
    manifest = manifest_at(root, key)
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
            raise
        publish(attempt/"success.json", encode(dict(sha256=digest(body))))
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


def compare(root, key):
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
        pairs.append([result[k]["returns"] for k in ("strategy", "benchmark")])
        metrics = result["strategy"]["metrics"]
        item.update(chosen=report["chosen"], growth=metrics["cagr"], drawdown=metrics["max_drawdown"],
                    sharpe=metrics["sharpe"], gain=result["excess_growth"],
                    double_gain=report["evaluation"]["2"]["excess_growth"])
    x = np.asarray(pairs)
    index = next(i for i, r in enumerate(done) if r["id"] == key)
    stats = family_test(x[:, 0], x[:, 1], index, block=p["block"], seed=p["seed"],
                        annualization=p["year"])
    return dict(protocol=p, entries=entries, selected_id=key, completed_finalists=stats,
                declared_trials=sum(r["trials"] for r in entries),
                warning="Exploratory. Correction covers completed finalists in this group only.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, default=Path("data/agent_lab"))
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
        print(freeze(root, args.protocol, args.idea))
        return
    if args.action == "list":
        output = list(inventory(root))
    elif args.action == "compare":
        output = compare(root, args.id)
    else:
        report = run(root, args.id, verify=args.action == "verify")
        output = dict(id=args.id, chosen=report["chosen"], report=str(root/args.id/"report.json"),
                      growth_gaps={k: v["excess_growth"] for k, v in report["evaluation"].items()})
    print(json.dumps(output, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
