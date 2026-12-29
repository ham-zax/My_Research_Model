"""Synthetic checks that the rejection lab is causal, fair and able to reject."""
from dataclasses import replace
from datetime import date, timedelta
import json

import numpy as np
import pytest

from mfsm_sim import strategy_lab as lab
from mfsm_sim.real_data import SpotMarketPanel
from mfsm_sim.rotation_audit import FUNDS, WARMUP
from mfsm_sim.structural_alpha import strategy_haa_with_vix_and_overnight
from mfsm_sim.structural_data import VolatilityRadarPanel


def market(n=900, seed=0, start=date(2008, 1, 1)):
    g = np.random.default_rng(seed)
    r = .0003 + .009*g.standard_normal((n, 1)) + .006*g.standard_normal((n, len(FUNDS)))
    r[:, FUNDS.index("IEF")] = .0001 + .003*g.standard_normal(n)
    r[:, FUNDS.index("TIP")] = .0001 + .003*g.standard_normal(n)
    r[:, FUNDS.index("BIL")] = .00005
    r[0] = 0
    c = 100*np.cumprod(1+r, axis=0)
    o = c*(1+.002*g.standard_normal(c.shape))
    days, d = [], start
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d.isoformat())
        d += timedelta(1)
    p = SpotMarketPanel("US", FUNDS, tuple(days), c, c.copy(), o, np.maximum(o, c)*1.001,
                        np.minimum(o, c)*.999, np.full(c.shape, 1e8))
    vix3m = np.full(n, 20.)
    return p, VolatilityRadarPanel(p.dates, 20*g.uniform(.8, 1.1, n), vix3m)


def test_all_parts_on_is_exactly_the_current_model():
    p, v = market()
    expected = strategy_haa_with_vix_and_overnight(p, v, use_vix_radar=True, vix_panic_cut=.5)
    np.testing.assert_allclose(lab.rule_targets(p, v, lab.Rule())[WARMUP:], expected[WARMUP:], atol=1e-12)


def test_every_component_changes_the_portfolio_and_stays_long_only():
    p, v = market()
    full = lab.rule_targets(p, v, lab.Rule())
    for name in lab.COMPONENTS:
        w = lab.rule_targets(p, v, replace(lab.Rule(), **{name: False}))
        assert abs(w-full).max() > .01, name
        assert w.min() >= 0
        np.testing.assert_allclose(w.sum(axis=1), 1)
    plain = lab.rule_targets(p, v, lab.Rule(**dict.fromkeys(lab.COMPONENTS, False)))
    np.testing.assert_allclose(plain[-1, [p.idx(s) for s in lab.OFFENSIVE]], 1/8)


def test_targets_and_benchmark_ignore_later_prices():
    p, v = market()
    q, u = market(seed=9)
    t = 600
    bars = {k: np.vstack((getattr(p, k)[:t], getattr(q, k)[t:])) for k in
            ("close", "raw_close", "open", "high", "low", "volume")}
    changed = replace(p, **bars)
    radar = VolatilityRadarPanel(p.dates, np.r_[v.vix[:t], u.vix[t:]], v.vix3m)
    np.testing.assert_array_equal(lab.rule_targets(p, v, lab.Rule())[:t],
                                  lab.rule_targets(changed, radar, lab.Rule())[:t])
    np.testing.assert_array_equal(lab.moving_average(p)[:t], lab.moving_average(changed)[:t])


def test_locked_prices_are_refused():
    p, v = market(start=date(2024, 1, 1))
    assert p.dates[-1] > lab.LOCK
    with pytest.raises(ValueError, match="reserved"):
        lab.Lab(p, v)


def test_a_disguised_stock_bill_mix_has_no_advantage():
    p, v = market()
    study = lab.Lab(p, v)
    r = lab.replay(p, lab.mix(p, SPY=.6, BIL=.4))
    result, m = study.compare(r)
    assert result["stock_share"] == pytest.approx(.6, abs=1e-3)
    assert abs(result["gain"]["cagr"]) < 1e-4
    # A strategy riskier than stocks is never matched with leverage.
    assert lab.stock_share(2*r, r, np.zeros_like(r)) == 1


def test_walk_forward_choice_cannot_see_its_own_year():
    p, v = market(n=2400)
    study = lab.Lab(p, v)
    g = np.random.default_rng(1)
    rules = [lab.Rule(), lab.Rule(top_n=2)]
    bills = study.base(lab.Setup())[1]
    returns = {r: bills + g.normal(0, .001, len(bills)) for r in rules}
    years = np.array([int(d[:4]) for d in study.dates])
    returns[rules[0]] = returns[rules[0]] + .001*(years < years[-1])
    # The second rule is spectacular only in the final evaluation year.
    returns[rules[1]] = returns[rules[1]] + .1*(years == years[-1])
    report = lab.walk_forward(study, returns)
    assert report["choices"][str(years[-1])]["top_n"] == 3
    assert len(report["selected"]["years"]) == years[-1] - years[0] - 7 + 1


def test_search_penalty_controls_luck_and_real_gains_survive():
    passes = {"single_p": 0, "family_p": 0}
    for seed in range(60):
        noise = np.random.default_rng(seed).standard_t(4, (20, 1500))*.007
        best = int((noise.mean(axis=1)/noise.std(axis=1)).argmax())
        result = lab.family_test(noise, np.zeros_like(noise), best, draws=199)
        for k in passes:
            passes[k] += result[k] <= .1
    # Picking the luckiest of 20 usually looks good alone and rarely after correction.
    assert passes["single_p"] > 40 and passes["family_p"] <= 12
    noise[3] += .003
    assert lab.family_test(noise, np.zeros_like(noise), 3, draws=499)["family_p"] < .02


def test_shocks_are_local_and_missing_bars_do_not_trade():
    p, v = market()
    t = 500
    q, _ = lab.joint_decline(p, v, t)
    np.testing.assert_allclose(q.returns()[t:t+15, p.idx("SPY")], -.012)
    np.testing.assert_allclose(q.returns()[t+15:], p.returns()[t+15:])
    np.testing.assert_allclose(q.close[:t], p.close[:t])
    q, u = lab.false_panic(p, v, t)
    assert np.prod(1+q.returns()[t:t+7, p.idx("SPY")]) == pytest.approx(1)
    assert (u.vix[t:t+3] > 1.02*u.vix3m[t:t+3]).all()
    q = lab.missing_quotes(p, .05)
    hole = tuple(np.argwhere(~q.observed)[0])
    assert q.close[hole] == q.close[hole[0]-1, hole[1]]
    assert np.isfinite(lab.replay(q, lab.rule_targets(q, v, lab.Rule()))).all()


def test_gates_separate_reject_unproven_and_pass():
    good = {k: {"value": 1, "pass": True} for k in
            ("net_return", "double_cost", "tail_risk", "walk_forward")}
    assert lab.decide(good)["verdict"] == "PAPER_TRADE"
    assert lab.decide({**good, "walk_forward": {"value": 0, "pass": False}})["verdict"] == "UNPROVEN"
    assert lab.decide({**good, "tail_risk": {"value": 0, "pass": False}})["verdict"] == "REJECT"


def test_whole_study_runs_offline_and_is_recorded_once(tmp_path, monkeypatch):
    p, v = market(n=2300)
    monkeypatch.setattr(lab, "component_rules", lambda: [
        lab.Rule(**dict.fromkeys(lab.COMPONENTS, False)), lab.Rule(),
        *[replace(lab.Rule(), **{k: False}) for k in lab.COMPONENTS]])
    monkeypatch.setattr(lab, "component_effects", lambda results: {})
    monkeypatch.setattr(lab, "setting_rules", lambda: [lab.Rule(), *lab.neighbours()])
    monkeypatch.setattr(lab, "stress_jobs", lambda p, n: [
        ("cost", 2.), ("missing", .01), ("joint_decline", 500), ("false_panic", 500),
        ("offset", 3), ("without", "QQQ"), ("shuffle_3_months", 0)])
    report = lab.study(p, v)
    assert report["verdict"] in ("REJECT", "UNPROVEN", "PAPER_TRADE")
    assert len(report["scorecard"]) == 8
    a, b = (lab.record(report, tmp_path) for _ in range(2))
    assert a == b and len((tmp_path/"registry.jsonl").read_text().splitlines()) == 1
    assert json.loads(a.read_text())["failed"] == report["failed"]


def test_large_account_reconciles_but_a_lost_cent_is_caught():
    from mfsm_sim.spot_replay import fund_universe, reconcile, run_spot_replay
    p, v = market(n=2300)
    u = fund_universe(p)
    w = np.column_stack((lab.rule_targets(p, v, lab.Rule()), np.zeros(p.n_days)))
    book = run_spot_replay(u, w, initial_cash=1e8, participation=.01, friction=lab.FRICTION)
    day = int(np.flatnonzero(book.cash < 1e-6)[-1])
    cash = book.cash.copy()
    cash[day] += .01
    with pytest.raises(ValueError, match="unreconciled cash"):
        reconcile(u, replace(book, cash=cash))
