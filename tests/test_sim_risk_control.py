from dataclasses import replace
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from mfsm_sim.harness import Strategy, TradeSpec, run_paired_episode
from mfsm_sim.strategies import BuyDip, FlexibleLearner, FlowRule, tape_features
from mfsm_sim.world import PublicRow

_spec = spec_from_file_location('sim_edge_runner',
                                Path(__file__).parents[1] / 'scripts/run_mfsm_sim_edge.py')
_runner = module_from_spec(_spec)
_spec.loader.exec_module(_runner)
add_vetoed_strategies, summarize = _runner.add_vetoed_strategies, _runner.summarize


class VetoedBuy(Strategy):
    name = 'actual_veto'

    def __init__(self, selector):
        self.selector = selector

    def decide(self, tape, spec):
        return int(self.selector.decide(tape, spec) == 1)


def test_derived_veto_matches_executed_strategy_for_buy_sell_and_flat():
    seed = 0
    # Thresholds force each possible selector decision on the same public path.
    selectors = (FlowRule(buy_above=-float('inf')),
                 FlowRule(buy_above=float('inf'), sell_below=float('inf')),
                 FlowRule(buy_above=float('inf'), sell_below=None))
    for selector in selectors:
        row = run_paired_episode(seed, [BuyDip(), selector, VetoedBuy(selector)],
                                 replace(TradeSpec(), trigger_return=0))
        assert row['triggered']
        (name,) = add_vetoed_strategies([row], [selector.name])
        assert row['actions'][name] == row['actions']['actual_veto']
        assert row['pnl'][name] == row['pnl']['actual_veto']


def test_veto_summary_includes_flat_episodes_in_tail_and_mean():
    rows = []
    for seed in range(20):
        rows.append({'seed': seed, 'triggered': True,
                     'actions': {'S1_buy_dip': 1, 'selector': 1 if seed else -1},
                     'pnl': {'S1_buy_dip': -100 if seed == 0 else 2}})
    (name,) = add_vetoed_strategies(rows, ['selector'])
    rows.append({'seed': 20, 'triggered': False})
    summary = summarize(rows[:-1], [name], [], include_worst=True)[name]
    assert summary['mean_pnl'] == 1.9
    assert summary['cvar_5pct'] == 0
    assert summary['trade_rate'] == 0.95
    assert summary['worst_episode'] == {'seed': 0, 'pnl': 0}
    assert 'actions' not in rows[-1]


def test_runner_writes_report_when_no_episode_triggers(tmp_path, monkeypatch):
    output = tmp_path / 'run' / 'result.json'
    monkeypatch.setattr(sys, 'argv', [
        'run', '--start', '0', '--count', '1', '--risk-control',
        '--secondary-start', '0', '--output', str(output),
    ])
    _runner.main()
    report = json.loads(output.read_text())
    assert report['episodes'] == 1
    assert report['triggered'] == 0
    assert report['all'] == report['by_scenario'] == report['secondary']['all'] == {}


def test_flexible_strategy_predicts_from_public_tape():
    tape = tuple(PublicRow(tick, 100 - tick, 2, -1) for tick in range(1, 9))
    seen = []

    def predict(features):
        seen.append(features)
        return 0.8, 1.2

    fitted = SimpleNamespace(predict_pnls=predict, margin=1.0)
    strategy = FlexibleLearner(fitted)
    assert not strategy.uses_hidden_state
    assert strategy.decide(tape, TradeSpec()) == -1
    assert seen == [tape_features(tape, TradeSpec())]


@pytest.mark.parametrize('seeds', (range(10000, 10001), range(14999, 15001),
                                   range(19999, 20001)))
def test_flexible_reporting_rejects_fit_or_selection_overlap(seeds):
    model = SimpleNamespace(fit_seed_range=(10000, 15000),
                            selection_seed_range=(15000, 20000), trade_spec=TradeSpec())
    with pytest.raises(SystemExit, match='overlap'):
        _runner.validate_flexible_model(model, seeds, TradeSpec())


def test_flexible_reporting_accepts_separate_range_and_checks_trade_spec():
    model = SimpleNamespace(fit_seed_range=(10000, 15000),
                            selection_seed_range=(15000, 20000), trade_spec=TradeSpec())
    _runner.validate_flexible_model(model, range(1000), TradeSpec())
    with pytest.raises(SystemExit, match='trade spec'):
        _runner.validate_flexible_model(model, range(1000), replace(TradeSpec(), horizon=10))
    model.fit_seed_range = None
    with pytest.raises(SystemExit, match='must record'):
        _runner.validate_flexible_model(model, range(1000), TradeSpec())
