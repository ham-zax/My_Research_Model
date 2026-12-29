"""Hand-calculated spot ledgers. No downloads, cache, or market history."""

from dataclasses import replace

import numpy as np
import pytest

from mfsm_sim.real_backtest import run_simplex_backtest
from mfsm_sim.real_data import SpotMarketPanel
from mfsm_sim.reality_engine import FrictionConfig, run_realistic_spot_backtest


def _panel():
    # A doubles on the split date. Its opening price equals the previous close.
    close = np.array([[10., 1.], [10., 1.], [10., 1.], [20., 1.], [20., 1.], [20., 1.]])
    opening = np.vstack((close[:1], close[:-1]))
    return SpotMarketPanel(
        name="ledger", symbols=("A", "BILL"),
        dates=tuple(f"2024-01-{i:02d}" for i in (1, 2, 3, 5, 6, 7)),
        close=close, raw_close=close, open=opening, high=close, low=opening,
        volume=np.ones_like(close),
    )


def _replay(mode, panel, weights, cost=100.0, start=1):
    if mode == "simple":
        return run_simplex_backtest("simple", panel, weights, cost_bps=cost, cash_col_index=1)
    return run_realistic_spot_backtest(
        mode, panel, weights, cash_col_index=1, eval_start_index=start,
        friction=FrictionConfig(base_fee_bps=cost, base_spread_bps=0, execution_mode=mode),
    )


@pytest.mark.parametrize("split", ["2024-01-04", "2024-01-05"])
def test_split_partitions_the_evaluation_period_once(split):
    p = _panel()
    m = run_simplex_backtest(
        "partition", p, np.tile([1., 0.], (6, 1)), cost_bps=0,
        eval_start_date=p.dates[1], oos_split_date=split,
    ).metrics
    before, after = m["in_sample"], m["out_of_sample"]
    assert before["days"] + after["days"] == m["full"]["days"] == 5
    assert before["end_date"] < split <= after["start_date"]
    assert before["total_return"] == 0 and after["total_return"] == 1


def test_early_split_cannot_reintroduce_warmup():
    p = _panel()
    m = run_simplex_backtest(
        "warmup", p, np.tile([1., 0.], (6, 1)),
        eval_start_date=p.dates[4], oos_split_date=p.dates[1],
    ).metrics
    assert m["in_sample"]["days"] == 0
    assert m["out_of_sample"] == m["full"]


@pytest.mark.parametrize("mode", ["simple", "close", "next_open"])
def test_fees_reduce_investable_cash_before_the_move(mode):
    # Switch between two traded assets at 1% per leg, then double, then exit.
    weights = np.eye(2)[[1, 1, 0, 1, 1, 1]]
    bt = _replay(mode, _panel(), weights)
    np.testing.assert_allclose(bt.turnover, [0, 0, 0, 2, 2, 0])
    np.testing.assert_allclose(bt.equity, [1, 1, 1, 1.96, 1.9208, 1.9208])
    np.testing.assert_allclose(bt.cash_weight, [1, 1, 1, 0, 1, 1])


@pytest.mark.parametrize("mode", ["close", "next_open"])
def test_only_evaluated_trades_contribute_to_fee_diagnostics(mode):
    weights = np.tile([1., 0.], (6, 1))
    bt = _replay(mode, _panel(), weights, start=2)
    assert bt.metrics["full"]["avg_effective_cost_bps"] == 0
    assert bt.metrics["full"]["max_effective_cost_bps"] == 0
    assert bt.metrics["full"]["total_return"] == pytest.approx(1.)
    assert _replay(mode, _panel(), weights, start=6).metrics["full"]["days"] == 0


@pytest.mark.parametrize("mode", ["simple", "next_open"])
@pytest.mark.parametrize("cost", [-1., np.nan, np.inf, 6000.])
def test_invalid_or_unaffordable_fees_cannot_create_wealth_or_debt(mode, cost):
    with pytest.raises(ValueError):
        _replay(mode, _panel(), np.tile([1., 0.], (6, 1)), cost)


@pytest.mark.parametrize("mode", ["simple", "next_open"])
def test_duplicate_dates_and_invalid_prices_are_rejected(mode):
    p = _panel()
    weights = np.tile([1., 0.], (6, 1))
    with pytest.raises(ValueError, match="dates"):
        _replay(mode, replace(p, dates=(p.dates[1], *p.dates[1:])), weights)
    bad = p.close.copy()
    bad[-1, 0] = np.nan
    with pytest.raises(ValueError, match="close"):
        _replay(mode, replace(p, close=bad), weights)


def test_whole_number_prices_preserve_fractional_returns():
    panel = _panel()
    close = panel.close.astype(int)
    close[1, 0] = 11
    assert replace(panel, close=close).returns()[1, 0] == pytest.approx(.1)


def test_next_open_trades_do_not_depend_on_the_units_of_the_quote():
    panel = _panel()
    tiny = replace(panel, **{
        field: getattr(panel, field) * 1e-12
        for field in ("close", "raw_close", "open", "high", "low")
    })
    weights = np.eye(2)[[1, 1, 0, 1, 1, 1]]
    normal = _replay("next_open", panel, weights)
    scaled = _replay("next_open", tiny, weights)
    np.testing.assert_allclose(scaled.equity, normal.equity)


def test_single_day_holdout_includes_its_first_loss():
    p = _panel()
    weights = np.eye(2)[[1, 1, 1, 1, 0, 0]]
    bt = run_simplex_backtest(
        "last", p, weights, cost_bps=100, cash_col_index=1, oos_split_date=p.dates[-1],
    )
    last = bt.metrics["out_of_sample"]
    assert last["days"] == 1
    assert last["max_drawdown"] == pytest.approx(-.02)


def test_pure_cash_has_no_spread_in_realistic_execution():
    p = _panel()
    weights = np.eye(3)[[2, 2, 0, 2, 2, 2]]
    bt = run_realistic_spot_backtest(
        "cash", p, weights, eval_start_index=1,
        friction=FrictionConfig(base_fee_bps=100, base_spread_bps=0),
    )
    assert bt.equity[-1] == pytest.approx(.99 * 2 * .99)
