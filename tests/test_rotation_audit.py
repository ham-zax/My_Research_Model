"""Synthetic controls for the offline US audit and shared fund ledger."""
from dataclasses import replace
from datetime import date, timedelta
import json

import numpy as np
import pytest

from mfsm_sim.real_data import SpotMarketPanel
from mfsm_sim.reality_engine import FrictionConfig
from mfsm_sim.spot_replay import fund_universe, run_spot_replay
from mfsm_sim.structural_data import VolatilityRadarPanel


def sample():
    # Distribution on day two halves raw prices. Reinvested wealth is unchanged.
    c = np.array([[100.], [100.], [110.], [99.], [98.], [101.]])
    raw = c.copy()
    raw[2:] /= 2
    dates = tuple(str(date(2024, 1, 1)+timedelta(i)) for i in range(len(c)))
    return SpotMarketPanel("stock", ("X",), dates, c, raw, raw, raw, raw, 1e5*np.ones_like(c))


def test_fund_units_preserve_total_returns_and_dollar_capacity():
    p = sample()
    u = fund_universe(p)
    np.testing.assert_allclose(u.panel.open*u.panel.volume, p.open*p.volume)
    w = np.tile([1., 0.], (6, 1))
    b = run_spot_replay(u, w, initial_cash=100, participation=.01,
                        friction=FrictionConfig(0, 0), trading_days_per_year=252)
    np.testing.assert_allclose(b.equity, p.close[:, 0])
    assert b.metrics["cagr"] == pytest.approx(1.01**(252/5)-1)
    assert np.count_nonzero(b.fills) == 1


def test_shuffle_preserves_whole_rows_gaps_and_total_growth():
    from mfsm_sim.rotation_audit import permute_blocks
    p = sample()
    raw_open = p.raw_close * np.linspace(.95, 1.05, 6)[:, None]
    p = replace(p, open=raw_open)
    v = VolatilityRadarPanel(p.dates, np.arange(6)+10, np.arange(6)+12)
    q, radar = permute_blocks(p, v, block=2, seed=3, start=2)
    order = radar.vix - 10
    assert sorted(order) == list(range(6)) and list(order[:2]) == [0, 1]
    assert not np.array_equal(order, np.arange(6))
    np.testing.assert_array_equal(radar.vix3m, v.vix3m[order])
    np.testing.assert_allclose(q.returns(), p.returns()[order], atol=1e-12)
    np.testing.assert_allclose(q.open/q.close, (p.open/p.raw_close)[order])
    np.testing.assert_allclose(q.close[-1], p.close[-1])
    np.testing.assert_allclose(q.volume*q.open, (p.volume*p.open)[order])


def test_bad_or_missing_rows_are_not_silently_intersected(tmp_path):
    from mfsm_sim.rotation_audit import read_bars
    row = dict(date="2025-01-02", open=100, close=101, adj_close=101,
               high=102, low=99, volume=10)
    path = tmp_path/"SPY.json"
    for records in ([row, row], [dict(row, low=110)], [dict(row, adj_close=float("nan"))],
                    [dict(row, volume=0)], [dict(row, date="2025-02-30")]):
        path.write_text(json.dumps(records))
        with pytest.raises(ValueError):
            read_bars(path)


def test_volume_flag_identifies_the_correct_fund_and_preserves_input():
    from mfsm_sim.rotation_audit import volume_flags
    volume = np.full((21, 2), 200_000.)
    volume[-1, 1] = 1200
    p = replace(sample(), dates=tuple(map(str, range(21))), symbols=("A", "B"), volume=volume)
    assert volume_flags(p) == [("20", "B", 1200.)]
    assert p.volume[-1, 1] == 1200


def test_calendar_alignment_rejects_missing_radar_and_fund_sessions(tmp_path):
    from mfsm_sim.rotation_audit import FUNDS, RADAR, load_us
    rows = [dict(date=str(date(2020, 1, 1) + timedelta(i)), open=10, high=11,
                 low=9, close=10, adj_close=10, volume=100) for i in range(254)]
    for symbol in FUNDS + RADAR:
        (tmp_path / f"{symbol}.json").write_text(json.dumps(rows))
    dates = rows[0]["date"], rows[-1]["date"]
    panel, radar, hashes = load_us(tmp_path, *dates)
    assert panel.dates == radar.dates and len(hashes) == 13
    for symbol in ("VIX", "GLD", "SPY"):
        path = tmp_path / f"{symbol}.json"
        path.write_text(json.dumps(rows[:40] + rows[41:]))
        with pytest.raises(ValueError, match="missing|extra session"):
            load_us(tmp_path, *dates)
        path.write_text(json.dumps(rows))


def test_calendar_blocks_stay_intact_across_year_boundary():
    from mfsm_sim.rotation_audit import permute_blocks
    p = replace(sample(), dates=("2023-09-29", "2023-10-02", "2023-12-29",
                                 "2024-01-02", "2024-03-28", "2024-04-01"))
    v = VolatilityRadarPanel(p.dates, np.arange(6), np.arange(6)+1)
    _, radar = permute_blocks(p, v, block=3, months=True, start=1, seed=3)
    order = list(radar.vix)
    assert order[0] == 0 and order != list(range(6))
    for first in (1, 3):
        assert order.index(first+1) == order.index(first)+1


def test_warmup_cannot_fund_trades_and_delayed_entry_pays_costs():
    from mfsm_sim.rotation_audit import replay_funds
    p = sample()
    targets = {"fund": np.ones_like(p.close)}
    for delay in (1, 2):
        result = replay_funds(p, targets, start=3, delay=delay,
                              friction=FrictionConfig(10, 0))["fund"]
        assert result["start_date"] == p.dates[3]
        assert result["total_return"] == pytest.approx(101 / p.close[2+delay, 0] / 1.001 - 1)
