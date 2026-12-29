"""Does the shared lab tell the truth? Markets where the right answer is planted in advance."""
from datetime import date, timedelta

import numpy as np
import pytest

from mfsm_sim.agent_lab import encode, explore, parse, sample, submit
from mfsm_sim.lab_notes import board

DAYS, FIT, CAL = 1500, 300, 600


def make_market(folder, *, edge=0., overnight=0., seed=1, kind="synthetic"):
    """A is the market, B pays bill interest. Feature x says whether A does well next."""
    g = np.random.default_rng(seed)
    x = np.empty(DAYS)
    x[0] = 1
    for t in range(1, DAYS):  # the state flips about every 20 days
        x[t] = -x[t-1] if g.random() < .05 else x[t-1]
    r = .0004+.01*g.standard_normal(DAYS)
    r[1:] += edge*x[:-1]
    gap = overnight*np.r_[0, x[:-1]]
    rows, a, b = [], 100., 50.
    for t in range(DAYS):
        o = a*(1+gap[t])
        c = o*(1+r[t]-gap[t])
        b *= 1.00008
        rows.append(dict(date=str(date(2015, 1, 1)+timedelta(t)), features={"x": float(x[t])},
                         bars={"A": [o, max(o, c), min(o, c), c, 1e7], "B": [b, b, b, b, 1e7]}))
        a = c
    p = dict(data="bars.json", source="planted", kind=kind, symbols=["A", "B"], year=365,
             fit_end=rows[FIT-1]["date"], calibration_end=rows[CAL-1]["date"],
             evaluation_end=rows[-1]["date"], capital=10000, delay=1, participation=.01,
             fee_bps=10, spread_bps=4, panic=0, seed=1, market={"A": 1.}, safe="B",
             rebalance=30, selection="sharpe", block=30)
    folder.mkdir(parents=True, exist_ok=True)
    (folder/"bars.json").write_bytes(encode(rows))
    (folder/"p.json").write_bytes(encode(p))
    return folder/"p.json", rows


def write(file, name, body, trials="[{}]", data="{}"):
    idea = file.with_name(name+".py")
    idea.write_text(f"""import random
SPEC = {{"author": "{name}", "name": "{name}", "hypothesis": "h", "reject_if": "r",
        "trials": {trials}, "data": {data}}}
def fit(history, params, seed):
    state = [None]
    rng = random.Random(params.get("seed", seed))
    def decide(days, account):
{body}
    return decide
""")
    return idea


FOLLOW = """        want = "A" if days[-1].features["x"] > 0 else "B"
        if want == state[0]: return None
        state[0] = want
        return {want: 1.}"""


def judge(tmp_path, file, idea):
    return submit(tmp_path/"store", file, idea, tmp_path/"history.jsonl")


def test_real_edge_is_found(tmp_path):
    file, _ = make_market(tmp_path, edge=.0025)
    result = judge(tmp_path, file, write(file, "follow", FOLLOW))
    assert result["verdict"].startswith("CANDIDATE"), result["failed"]
    assert result["gain"]["normal"] > result["gain"]["double_cost"] > 0


def test_same_rule_without_the_edge_is_not_a_candidate(tmp_path):
    file, _ = make_market(tmp_path)
    assert not judge(tmp_path, file, write(file, "follow", FOLLOW))["verdict"].startswith("CANDIDATE")


def test_jump_before_the_first_possible_trade_earns_nothing(tmp_path):
    """The signal is perfect for the next opening gap, which nobody acting on the close can catch."""
    file, _ = make_market(tmp_path, overnight=.01)
    # A flips every other day here, so each gap belongs to the state that has just ended.
    rows = parse((tmp_path/"bars.json").read_bytes())
    a = 100.
    for t, row in enumerate(rows):
        x = 1. if t % 2 else -1.
        o = a*(1+(.01 if x < 0 else -.01))
        a = o*1.0001
        row["features"]["x"] = x
        row["bars"]["A"] = [o, max(o, a), min(o, a), a, 1e7]
    (tmp_path/"bars.json").write_bytes(encode(rows))
    result = judge(tmp_path, file, write(file, "gap", FOLLOW))
    assert result["verdict"].startswith("REJECTED")


def test_four_lucky_days_are_exposed(tmp_path):
    """C does nothing except jump 15% on four days, and the idea happens to hold it then."""
    file, rows = make_market(tmp_path)
    price = 10.
    for t, row in enumerate(rows):
        jump = 1.15 if t in (700, 800, 900, 1000) else 1.
        row["bars"]["C"] = [price, price*jump, price, price*jump, 1e8]
        price *= jump
    (tmp_path/"bars.json").write_bytes(encode(rows))
    file.write_bytes(encode(dict(parse(file.read_bytes()), symbols=["A", "B", "C"])))
    body = """        want = "C" if len(days) in (700, 800, 900, 1000) else "B"
        if want == state[0]: return None
        state[0] = want
        return {want: 1.}"""
    result = judge(tmp_path, file, write(file, "burst", body))
    assert result["gain"]["normal"] > .05
    assert "ahead without its best 5 bars" in result["failed"]


def test_more_market_risk_is_not_skill(tmp_path):
    file, _ = make_market(tmp_path)
    hold = '        return {"A": 1.} if state[0] is None and not state.append(1) and len(state) == 2 else None'
    result = judge(tmp_path, file, write(file, "hold", hold))
    assert result["growth"] > .1 and abs(result["gain"]["normal"]) < .005
    assert not result["verdict"].startswith("CANDIDATE")


def test_monkeys_do_not_become_candidates(tmp_path):
    """Forty agents flip coins on one market. The count of attempts must hold luck down."""
    file, _ = make_market(tmp_path, kind="historical")
    monkey = """        if len(days) % 20: return None
        return {"A": 1.} if rng.random() < .5 else {"B": 1.}"""
    results = [judge(tmp_path, file, write(file, f"monkey{i}", monkey, f'[{{"seed": {i}}}]'))
               for i in range(40)]
    assert sum(r["gain"]["normal"] > 0 for r in results) >= 5  # several look like winners
    assert [r["attempts_on_this_market"] for r in results] == list(range(1, 41))
    assert not [r["name"] for r in results if r["verdict"].startswith("CANDIDATE")]
    table = board(tmp_path/"history.jsonl", tmp_path/"log.md")
    assert len(table) == 40 and all("chance_of_luck" in row for row in table)


def test_exploring_never_scores_or_records_the_final_period(tmp_path):
    file, rows = make_market(tmp_path, edge=.0025, kind="historical")
    idea = write(file, "follow", FOLLOW)
    before = explore(file, idea)
    assert before["trials"][0]["gain"]["normal"] > 0
    assert before["period"] == [rows[FIT]["date"], rows[CAL-1]["date"]]
    for row in rows[CAL:]:
        row["bars"]["A"] = [1., 1., 1., 1., 1e7]
        row["features"]["x"] = -row["features"]["x"]
    (tmp_path/"bars.json").write_bytes(encode(rows))
    assert explore(file, idea) == before
    assert not (tmp_path/"history.jsonl").exists() and not (tmp_path/"store").exists()
    assert sample(file, tmp_path/"open.json")["last"] == rows[CAL-1]["date"]


def test_own_data_appears_only_once_public(tmp_path):
    file, rows = make_market(tmp_path)
    news = [dict(known=r["date"], tag=i, detail={"words": ["x"]}) for i, r in enumerate(rows)]
    news += [dict(known=rows[5]["date"]+"T09:00", tag="morning"), dict(known="2014-06-01", tag="old")]
    (tmp_path/"news.json").write_bytes(encode(news))
    body = """        for i, day in enumerate(days):
            tags = [r["tag"] for r in day.records["news"]]
            expected = [i] if i not in (0, 5) else ["old", 0] if i == 0 else ["morning", 5]
            assert tags == expected, (i, tags)
        return None if len(days) % 200 else {"A": .5}"""
    explore(file, write(file, "news", body, data='{"news": "news.json"}'))
    news[-1]["known"] = "2026-11-20"
    (tmp_path/"news.json").write_bytes(encode(news))
    with pytest.raises(ValueError, match="reserved"):
        explore(file, write(file, "news", body, data='{"news": "news.json"}'))


def with_third_asset(file, rows, last, payout):
    for i, row in enumerate(rows):
        if 650 <= i <= last:
            row["bars"]["C"] = [10., 10., 10., 10., 1e7]
    if payout is not None:
        rows[last+1]["settlements"] = {"C": payout}
    file.with_name("bars.json").write_bytes(encode(rows))
    p = parse(file.read_bytes())
    file.write_bytes(encode(dict(p, symbols=["A", "B", "C"])))


def test_dead_asset_costs_its_holders_and_cannot_be_ignored(tmp_path):
    file, rows = make_market(tmp_path)
    with_third_asset(file, rows, 900, None)
    buy = '        return {"C": .5} if "C" in days[-1].bars and not account.units["C"] else None'
    idea = write(file, "dead", buy)
    with pytest.raises(ValueError, match="stops trading"):
        judge(tmp_path, file, idea)
    with_third_asset(file, rows, 900, 0.)
    result = judge(tmp_path, file, idea)
    assert result["worst_loss"] < -.45 and result["verdict"].startswith("REJECTED")


def test_ordering_an_asset_without_a_price_fails_clearly(tmp_path):
    file, rows = make_market(tmp_path)
    with_third_asset(file, rows, DAYS-1, None)
    with pytest.raises(ValueError, match="no price for"):
        explore(file, write(file, "early", '        return {"C": .5}'))


def test_intraday_bars(tmp_path):
    file, rows = make_market(tmp_path, edge=.0025)
    for i, row in enumerate(rows):
        row["date"] = f"{date(2015, 1, 1)+timedelta(i//6)}T{4*(i % 6):02d}:00"
    (tmp_path/"bars.json").write_bytes(encode(rows))
    p = parse(file.read_bytes())
    file.write_bytes(encode(dict(p, year=2190, fit_end=rows[FIT-1]["date"],
                                 calibration_end=rows[CAL-1]["date"], evaluation_end=rows[-1]["date"])))
    assert judge(tmp_path, file, write(file, "four_hours", FOLLOW))["gain"]["normal"] > 0
    del rows[100]
    (tmp_path/"bars.json").write_bytes(encode(rows))
    with pytest.raises(ValueError, match="missing date"):
        explore(file, write(file, "four_hours", FOLLOW))
