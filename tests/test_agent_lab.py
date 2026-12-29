from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from mfsm_sim.agent_lab import (OutOfTime, against_equal_risk, attempt_record, compare, encode, freeze, inventory, manifest_at,
                                parse, read_result, run, simulate, validate)
from mfsm_sim.reality_engine import FrictionConfig
from mfsm_sim.spot_replay import run_spot_replay

EXAMPLES = Path(__file__).parents[1]/"experiments/agent_lab"


@pytest.fixture
def inputs(tmp_path):
    p = parse((EXAMPLES/"protocol.json").read_bytes())
    rows = [dict(date=str(date(2024, 1, 1)+timedelta(i)),
                 bars={"A": [100, 100, 100, 100, 1e5], "B": [50, 50, 50, 50, 100]},
                 features={"pressure": i % 3 - 1}) for i in range(366)]
    p["data"] = "bars.json"
    (tmp_path/"bars.json").write_bytes(encode(rows))
    (tmp_path/"protocol.json").write_bytes(encode(p))
    return tmp_path/"store", tmp_path/"protocol.json", rows


def test_actual_accounts_no_lookahead_or_warmup_pnl(inputs):
    root, file, rows = inputs
    p = parse(file.read_bytes())
    del p["data"]
    days, u, fit, cal = validate(p, rows)
    seen = []

    def decide(history, account):
        seen.append((len(history), account.cash, account.units["B"]))
        with pytest.raises(TypeError):
            history[-1].features["x"] = 1
        return {"B": .5} if len(seen) == 1 else None

    result = simulate(p, days, u, cal, len(days), decide, 1, True)
    assert seen[:3] == [(cal, 10000, 0), (cal+1, 10000, 0), (cal+2, 9949.825, 1)]
    assert result["metrics"]["partial_fills"] == 1
    assert result["metrics"]["fills"] == 1
    assert result["metrics"]["costs"] == pytest.approx(.175)
    assert result["returns"][0] == 0
    assert result["returns"][1] == pytest.approx(-.175/10000)
    assert result["metrics"]["days"] == len(rows)-cal


def test_ledger_equivalent_to_precomputed_orders(inputs):
    _, file, rows = inputs
    p = parse(file.read_bytes())
    del p["data"]
    days, u, fit, cal = validate(p, rows)
    result = simulate(p, days, u, cal, len(days), lambda d, a: {"B": .5}, 1, True)
    w = np.tile([0., 0., 1.], (len(days), 1))
    w[cal-1:] = [0, .5, .5]
    book = run_spot_replay(u, w, delay=2, initial_cash=10000, participation=.01,
                           friction=FrictionConfig(25, 10, 0))
    np.testing.assert_array_equal(result["returns"], book.daily_returns[cal:])
    np.testing.assert_array_equal(result["filled_units"], book.fills[cal:])


def test_frozen_sources_concurrent_registration_and_tamper(inputs):
    root, file, rows = inputs
    idea = file.with_name("idea.py")
    idea.write_bytes((EXAMPLES/"pressure.py").read_bytes())
    with ThreadPoolExecutor(4) as pool:
        keys = list(pool.map(lambda _: freeze(root, file, idea), range(8)))
    assert len(set(keys)) == 1
    key = keys[0]
    idea.write_text("raise RuntimeError")
    file.unlink()
    file.with_name("bars.json").unlink()
    original = run(root, key)
    assert run(root, key, verify=True) == original
    assert len(list(inventory(root))) == 1
    (root/key/"report.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="hash mismatch"):
        read_result(root/key)


def test_future_changes_cannot_select_trial_or_change_prior_fills(inputs):
    root, file, rows = inputs
    idea = EXAMPLES/"pressure.py"
    first = freeze(root, file, idea)
    a = run(root, first)
    # Shock a day actually exposed. A price change while in cash is invisible.
    position = np.cumsum(a["evaluation"]["normal"]["strategy"]["filled_units"], axis=0)[:, 0]
    shock = int(np.flatnonzero(position > 0)[-1])-len(position)
    assert -len(position) < shock < 0
    rows[shock]["bars"]["A"] = [100, 200, 100, 200, 1e5]
    file.with_name("bars.json").write_bytes(encode(rows))
    other = freeze(root, file, idea)
    b = run(root, other)
    assert a["calibration"] == b["calibration"] and a["chosen"] == b["chosen"]
    x, y = [r["evaluation"]["normal"]["strategy"]["returns"] for r in (a, b)]
    assert x[:shock] == y[:shock] and x[shock] != y[shock]
    assert len(compare(root, first)["entries"]) == 1
    run(root, freeze(root, file, EXAMPLES/"rotation.py"))
    assert compare(root, other)["statistics"]["trials"] == 2


@pytest.mark.parametrize("bad", ["{'A': -1}", "{'A': .8, 'B': .3}", "{'C': .1}", "{'A': float('nan')}"])
def test_failures_remain_visible(inputs, bad):
    root, file, _ = inputs
    idea = file.with_name("bad.py")
    idea.write_text((EXAMPLES/"rotation.py").read_text()+f"""
def fit(days, params, seed):
    assert len(days) == 91
    return lambda history, account: {bad}
""")
    key = freeze(root, file, idea)
    with pytest.raises(ValueError):
        run(root, key)
    item, = inventory(root)
    assert item["failures"] == 1 and not item["complete"]


def test_rejects_dates_incomplete_bars_and_overlap(inputs):
    root, file, rows = inputs
    p = parse(file.read_bytes())
    del p["data"]
    with pytest.raises(ValueError):
        validate(p, rows[:50]+rows[51:])
    with pytest.raises(ValueError):
        validate(dict(p, fit_end=p["calibration_end"]), rows)
    del rows[5]["bars"]["B"]
    with pytest.raises(ValueError):
        validate(p, rows)


def test_evaluation_fresh_and_double_cost_keeps_the_same_trial(inputs):
    root, file, _ = inputs
    idea = file.with_name("flat.py")
    idea.write_text((EXAMPLES/"rotation.py").read_text()+"""
def fit(history, params, seed):
    assert len(history) == 91
    def decide(days, account):
        if len(days) in (91, 182):
            assert account.cash == 10000 and account.units["A"] == 0
            return {"A": .2 if params["days"] == 8 else .8}
        return None
    return decide
""")
    p = parse(file.read_bytes())
    file.write_bytes(encode(dict(p, selection="total_return")))
    result = run(root, freeze(root, file, idea))
    assert result["chosen"] == 0
    base, stress = [result["evaluation"][k]["strategy"] for k in ("normal", "double_cost")]
    assert base["orders"] == stress["orders"] == [["2024-06-30", [.2, 0]]]
    assert base["metrics"]["costs"] == pytest.approx(7)
    assert stress["metrics"]["costs"] == pytest.approx(14)
    assert base["equity"][-1] == pytest.approx(9993)


def test_data_object_corruption_fails_before_execution(inputs):
    root, file, _ = inputs
    key = freeze(root, file, EXAMPLES/"pressure.py")
    manifest = parse((root/key/"manifest.json").read_bytes())
    (root/"objects"/manifest["lane"]["data"]).write_bytes(b"[]")
    with pytest.raises(ValueError, match="hash mismatch"):
        run(root, key)
    assert not (root/key/"result.json").exists()


HOLD = """
def fit(history, params, seed):
    return lambda days, account: %s if len(days) in (91, 182) else None
"""


@pytest.fixture
def market(inputs):
    """Fabricated prices labelled historical, so the tracked history is exercised."""
    root, file, rows = inputs
    g = np.random.default_rng(3)
    a = 100*np.cumprod(1+g.normal(.0015, .012, 366))
    b = 50*1.0002**np.arange(366)
    for i, row in enumerate(rows):
        row["bars"] = {"A": [a[i]]*4+[1e6], "B": [b[i]]*4+[1e6]}
    file.with_name("bars.json").write_bytes(encode(rows))
    p = parse(file.read_bytes())
    p.update(kind="historical", market={"A": 1.}, safe="B")
    file.write_bytes(encode(p))
    return root, file, file.with_name("history.jsonl")


def write(file, name, body, trials="[{}]"):
    idea = file.with_name(name+".py")
    idea.write_text(f"""SPEC = {{"author": "t", "name": "{name}", "hypothesis": "h",
        "reject_if": "r", "trials": {trials}}}\n"""+body)
    return idea


def test_market_risk_alone_earns_no_credit(market):
    root, file, history = market
    for weights in ({"A": 1.}, {"A": .5, "B": .5}):
        # Rebalance on the reference's schedule, so only the amount of risk differs.
        body = (HOLD % weights).replace("len(days) in (91, 182)", "(len(days)-182) % 30 == 0")
        key = freeze(root, file, write(file, f"hold{len(weights)}", body), history)
        for result in run(root, key, history=history)["evaluation"].values():
            # Volatility is matched on a daily blend but traded every 30 days: about 0.6% off.
            assert abs(result["excess_growth"]) < .01*result["strategy"]["metrics"]["cagr"]
            assert abs(result["sharpe_gain"]) < 1e-3


def test_wilder_strategy_is_diluted_to_market_risk():
    g = np.random.default_rng(0)
    m = g.normal(.0005, .01, 900)
    p = dict(market={"A": 1.}, safe=None, year=252)

    def replay(weights):
        return dict(returns=(weights["A"]*m).tolist(), metrics={})
    result = against_equal_risk(p, dict(returns=(2*m).tolist(), metrics={}), replay)
    assert result["market_share"] == 1 and result["strategy_share"] == pytest.approx(.5)
    assert result["excess_growth"] == pytest.approx(0, abs=1e-9)
    skilled = against_equal_risk(p, dict(returns=(2*m+.001).tolist(), metrics={}), replay)
    assert skilled["excess_growth"] > .1


def test_hiding_in_bills_is_not_the_best_sharpe(market):
    root, file, history = market
    body = """
def fit(history, params, seed):
    return lambda days, account: {params["s"]: 1.} if len(days) in (91, 182) else None
"""
    key = freeze(root, file, write(file, "pick", body, '[{"s": "B"}, {"s": "A"}]'), history)
    report = run(root, key, history=history)
    assert abs(report["calibration"][0]["sharpe"]) < 1e-9 < report["calibration"][1]["sharpe"]
    assert report["chosen"] == 1


def test_attempts_survive_new_settings_engine_failures_and_a_deleted_store(market, monkeypatch):
    root, file, history = market
    import mfsm_sim.agent_lab as module
    good = write(file, "good", HOLD % {"A": .5})
    base = parse(file.read_bytes())
    for change in ({}, {"seed": 7}, {"capital": 10001}, {"source": "renamed"}):
        file.write_bytes(encode({**base, **change}))
        freeze(root, file, good, history)
    file.write_bytes(encode(base))
    bad = freeze(root, file, write(file, "bad", HOLD % {"A": 2}), history)
    with pytest.raises(ValueError):
        run(root, bad, history=history)
    key = freeze(root, file, good, history)
    run(root, key, history=history)
    first = compare(root, key, history)
    assert first["attempts_on_this_market"] == 5
    stats = first["statistics"]
    assert first["chance_of_luck"] == min(1, stats["family_p"]+4*stats["single_p"])
    # Another store and a changed engine: old attempts still count, the same idea only once.
    monkeypatch.setattr(module, "engine", lambda: {"files": "edited"})
    other = root.with_name("other")
    again = freeze(other, file, good, history)
    assert again != key
    run(other, again, history=history)
    assert compare(other, again, history)["attempts_on_this_market"] == 5
    events = [parse(line)["event"] for line in history.read_bytes().splitlines()]
    assert events.count("failed") == 1 and events.count("finished") == 2
    # Unrelated symbols or earlier scored dates are separate questions.
    record = attempt_record(manifest_at(root, key), key)
    assert len(module.attempts_like(root, history, dict(record, symbols=["Z"]))) == 0
    assert len(module.attempts_like(root, history, dict(record, after="2025-01-01", end="2025-06-30"))) == 0


def test_invented_data_leaves_tracked_history_alone(inputs):
    root, file, _ = inputs
    history = file.with_name("history.jsonl")
    run(root, freeze(root, file, EXAMPLES/"pressure.py", history), history=history)
    assert not history.exists()


def test_reserved_dates_refused(inputs):
    root, file, rows = inputs
    p = parse(file.read_bytes())
    del p["data"]
    end = date(2026, 11, 20)
    late = [dict(r, date=str(end-timedelta(365-i))) for i, r in enumerate(rows)]
    p.update(fit_end=late[90]["date"], calibration_end=late[181]["date"], evaluation_end=str(end))
    with pytest.raises(ValueError, match="reserved"):
        validate(p, late)


def test_stuck_strategy_is_stopped_and_recorded(market):
    root, file, history = market
    body = """
def fit(history, params, seed):
    while True:
        try:
            while True: pass
        except Exception: pass
"""
    key = freeze(root, file, write(file, "stuck", body), history)
    with pytest.raises(OutOfTime):
        run(root, key, history=history, limit=.3)
    item, = inventory(root)
    assert item["failures"] == 1 and not item["complete"]
    assert b"stopped after" in history.read_bytes()


def test_engine_edited_by_another_agent_mid_run_does_not_break_this_one(inputs, monkeypatch):
    root, file, _ = inputs
    import mfsm_sim.agent_lab as module
    key = freeze(root, file, EXAMPLES/"pressure.py")
    monkeypatch.setattr(module, "fingerprint", lambda: {"files": "edited on disk"})
    run(root, key)
    assert compare(root, key)["id"] == key


def test_strong_idea_can_still_pass_after_many_attempts(market, monkeypatch):
    root, file, history = market
    import mfsm_sim.agent_lab as module
    key = freeze(root, file, write(file, "idea", HOLD % {"A": .5}), history)
    run(root, key, history=history)
    seen = {}
    monkeypatch.setattr(module, "attempts_like", lambda *a: set(map(str, range(1000))))
    real = module.family_test
    monkeypatch.setattr(module, "family_test", lambda *a, **k: seen.update(k) or real(*a, **dict(k, draws=99)))
    compare(root, key, history)
    assert 1000/(seen["draws"]+1) <= .1*.1


@pytest.mark.parametrize("name", ["us", "india", "crypto"])
def test_ready_markets_accept_the_template(name):
    import mfsm_sim.agent_lab as module
    protocol = EXAMPLES/f"{name}.json"
    if not (EXAMPLES/parse(protocol.read_bytes())["data"]).exists():
        pytest.skip("build it with markets.py")
    module.validate(*[(c, parse(d)) for c, d, *_ in [module.read_idea(protocol, EXAMPLES/"template.py")]][0])


def test_template_runs_unchanged(inputs):
    _, file, _ = inputs
    from mfsm_sim.agent_lab import explore
    assert len(explore(file, EXAMPLES/"template.py")["trials"]) == 2
