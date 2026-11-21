from dataclasses import replace
from math import isclose, isfinite, sqrt
from statistics import fmean

import pytest

from mfsm_sim.harness import (
    OracleStrategy, Strategy, TradeSpec, execute_trade, run_paired_episode,
)
from mfsm_sim.scenarios import draws_for, sample_episode
from mfsm_sim.strategies import BuyDip, Flat, FlowRule, SellDip, tape_features
from mfsm_sim.world import PublicRow, step


def first_triggered(start=0):
    for seed in range(start, start + 200):
        row = run_paired_episode(seed, [Flat()])
        if row["triggered"]:
            return seed, row
    raise AssertionError("no triggered development episode")


class Recorder(Strategy):
    name = "recorder"

    def __init__(self):
        self.tapes = []

    def decide(self, tape, spec):
        self.tapes.append(tape)
        return 0


def test_public_strategy_receives_only_published_rows_up_to_decision():
    seed, row = first_triggered()
    recorder = Recorder()
    run_paired_episode(seed, [recorder])
    (tape,) = recorder.tapes
    assert all(type(item) is PublicRow for item in tape)
    assert tape[-1].tick == row["decision_tick"]
    assert len(tape) == row["decision_tick"]
    assert set(PublicRow.__dataclass_fields__) == {"tick", "mark", "volume", "signed_volume"}


def test_flat_has_zero_pnl_and_dip_pnls_come_from_cash_accounting():
    seed, _ = first_triggered()
    row = run_paired_episode(seed, [Flat(), BuyDip(), SellDip()])
    assert row["pnl"]["S0_flat"] == 0
    assert row["pnl"]["S1_buy_dip"] != 0 and row["pnl"]["S2_sell_dip"] != 0


def test_round_trip_without_market_change_costs_impact_and_fees():
    episode = sample_episode(11)
    quiet = replace(episode.law, value_volatility=0.0, noise_scale=0.0, shock_tick=None,
                    base=replace(episode.law.base, buyer_speed=0.0))
    draws = draws_for(11, 60)
    spec = TradeSpec()
    for action in (1, -1):
        result = execute_trade(episode.world, quiet, draws, action, spec)
        assert result["pnl"] < 0 and isclose(result["residual"], 0, abs_tol=1e-9)
    free = replace(spec, fee_bps=0.0)
    no_impact = replace(quiet, base=replace(quiet.base, impact=0.0))
    result = execute_trade(episode.world, no_impact, draws, 1, free)
    assert isclose(result["pnl"], 0, abs_tol=1e-9)


def test_paired_strategies_share_the_prefix_and_decision_state():
    seed, _ = first_triggered()
    one = run_paired_episode(seed, [BuyDip()])
    two = run_paired_episode(seed, [SellDip(), BuyDip(), FlowRule()])
    assert one["pnl"]["S1_buy_dip"] == two["pnl"]["S1_buy_dip"]
    assert one["decision_tick"] == two["decision_tick"]


def test_oracle_decision_is_deterministic_per_seed():
    seed, _ = first_triggered()
    oracle = OracleStrategy(rollouts=4)
    first = run_paired_episode(seed, [oracle])
    second = run_paired_episode(seed, [oracle])
    assert first["actions"] == second["actions"] and first["pnl"] == second["pnl"]
    assert first["actions"]["S6_state_oracle"] in (-1, 0, 1)


def test_tape_features_are_causal_and_finite():
    episode = sample_episode(2)
    world = episode.world
    tape = ()
    for draw in draws_for(2, 60):
        world, record = step(world, episode.law, draw)
        tape += (record.public,)
    spec = TradeSpec()
    features = tape_features(tape[:40], spec)
    # Later rows must not change a summary computed at row 40.
    assert features == tape_features(tape[:40], spec)
    assert features["drop"] == tape[39].mark / tape[34].mark - 1
    assert all(isfinite(value) for value in features.values())


def feature_tape():
    # Pre-window returns: +10%, -10%, +20%, paired with flows 1, 2, 3.
    # Window returns: -10%, -5%, 0%, +10%.
    marks = (100, 110, 99, 118.8, 106.92, 101.574, 101.574, 111.7314)
    volumes = (1, 2, 3, 4, 2, 4, 8, 10)
    flows = (0, 1, 2, 3, -2, 4, 0, -10)
    return tuple(PublicRow(tick, mark, volume, flow)
                 for tick, (mark, volume, flow) in enumerate(zip(marks, volumes, flows)))


@pytest.mark.parametrize("flow_sign", (1, -1))
def test_tape_features_match_hand_computed_values_and_preserve_legacy(flow_sign):
    tape = feature_tape()
    tape = tape[:4] + tuple(replace(row, signed_volume=flow_sign * row.signed_volume)
                           for row in tape[4:])
    features = tape_features(tape, TradeSpec(trigger_window=4))
    assert features["worst_return"] == pytest.approx(-0.1)
    assert features["down_ticks"] == 2
    assert features["last_bounce"] == pytest.approx(0.1)
    assert features["volume_acceleration"] == 3
    assert features["sell_fraction"] == (0.5 if flow_sign == 1 else 0.25)
    assert features["pre_volatility"] == pytest.approx(sqrt(0.02))
    assert features["pre_impact_slope"] == pytest.approx(0.05)

    # Reproduce the original arithmetic exactly, including positive net buying.
    w = 4
    base_volume = fmean(row.volume for row in tape[:-w]) or 1e-12
    drop = tape[-1].mark / tape[-1 - w].mark - 1
    sell_flow = -sum(row.signed_volume for row in tape[-w:])
    legacy = {
        "drop": drop,
        "volume_ratio": sum(row.volume for row in tape[-w:]) / (w * base_volume),
        "sell_flow": sell_flow,
        "sell_flow_ratio": sell_flow / (w * base_volume),
        "flow_per_drop": sell_flow / max(1e-9, -100 * drop),
        "last_return": tape[-1].mark / tape[-2].mark - 1,
    }
    assert {key: features[key] for key in legacy} == legacy
    assert features["sell_flow"] == flow_sign * 8


def test_tape_features_zero_volume_and_constant_flow_fallbacks():
    spec = TradeSpec(trigger_window=4)
    tape = tuple(replace(row, volume=0, signed_volume=0) for row in feature_tape())
    features = tape_features(tape, spec)
    assert all(isfinite(value) for value in features.values())
    assert features["volume_acceleration"] == 0
    assert features["sell_fraction"] == 0
    assert features["pre_impact_slope"] == 0
    assert features["pre_volatility"] == pytest.approx(sqrt(0.02))
    constant_flow = tuple(replace(row, signed_volume=-3) for row in feature_tape())
    assert tape_features(constant_flow, spec)["pre_impact_slope"] == 0


def test_tape_features_short_history_and_negative_last_tick():
    tape = (PublicRow(0, 100, 0, 0), PublicRow(1, 90, 2, -2),
            PublicRow(2, 81, 4, -4))
    features = tape_features(tape, TradeSpec(trigger_window=2))
    assert all(isfinite(value) for value in features.values())
    assert features["pre_volatility"] == 0
    assert features["pre_impact_slope"] == 0
    assert features["volume_acceleration"] == 0  # No rest after the last two rows.
    assert features["last_bounce"] == 0
    assert features["down_ticks"] == 2
    assert features["sell_fraction"] == 1


def test_tape_features_pre_window_timing_and_decision_cutoff():
    tape = feature_tape()
    spec = TradeSpec(trigger_window=4)
    features = tape_features(tape, spec)
    future = tape + (PublicRow(8, 1, 1e6, -1e6),)
    assert tape_features(future[:len(tape)], spec) == features
    changed_window = tape[:4] + tuple(replace(row, mark=200, signed_volume=999)
                                     for row in tape[4:])
    changed = tape_features(changed_window, spec)
    assert changed["pre_volatility"] == features["pre_volatility"]
    assert changed["pre_impact_slope"] == features["pre_impact_slope"]

    # Thirty pre-window returns need 31 marks; earlier marks/flows are excluded.
    long_tape = tuple(PublicRow(tick, 100, 1, tick % 2) for tick in range(40))
    long_tape += tuple(PublicRow(tick, 90, 1, -1) for tick in range(40, 44))
    original = tape_features(long_tape, spec)
    earlier_changed = tuple(replace(row, mark=1, signed_volume=999)
                            for row in long_tape[:9]) + long_tape[9:]
    truncated = tape_features(earlier_changed, spec)
    assert original["pre_volatility"] == truncated["pre_volatility"] == 0
    assert original["pre_impact_slope"] == truncated["pre_impact_slope"] == 0


@pytest.mark.parametrize("seed", range(5))
def test_untriggered_rows_carry_no_trades(seed):
    row = run_paired_episode(seed, [BuyDip()], TradeSpec(trigger_return=-0.99))
    assert row["triggered"] is False and "pnl" not in row
