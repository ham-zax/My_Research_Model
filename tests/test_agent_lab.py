from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from mfsm_sim.agent_lab import (compare, encode, freeze, inventory, parse, read_result,
                                run, simulate, validate)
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
    position = np.cumsum(a["evaluation"]["1"]["strategy"]["filled_units"], axis=0)[:, 0]
    shock = int(np.flatnonzero(position > 0)[-1])-len(position)
    assert -len(position) < shock < 0
    rows[shock]["bars"]["A"] = [100, 200, 100, 200, 1e5]
    file.with_name("bars.json").write_bytes(encode(rows))
    other = freeze(root, file, idea)
    b = run(root, other)
    assert a["calibration"] == b["calibration"] and a["chosen"] == b["chosen"]
    x, y = [r["evaluation"]["1"]["strategy"]["returns"] for r in (a, b)]
    assert x[:shock] == y[:shock] and x[shock] != y[shock]
    assert len(compare(root, first)["entries"]) == 1
    run(root, freeze(root, file, EXAMPLES/"rotation.py"))
    assert compare(root, other)["completed_finalists"]["trials"] == 2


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
    base, stress = [result["evaluation"][k]["strategy"] for k in ("1", "2")]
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
