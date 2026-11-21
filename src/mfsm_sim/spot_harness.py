"""Spot-only, long-only paired evaluation harness for MFSM research experiments.

Enforces three strict invariants on every trade:
1. No short selling: allocations must lie in [0.0, 1.0].
2. No derivatives or margin: trader starts with 0.0 units and pure spot cash;
   orders buy strictly with available cash and unwind strictly the filled units.
3. Zero lookahead: public strategies see only the causal tape up to decision_tick.
"""

from __future__ import annotations

from dataclasses import replace
from math import isfinite, sqrt
from random import Random
from statistics import fmean

from .scenarios import Episode, Priors, draws_for, sample_episode
from .spot_config import SpotExecutionConfig, SpotExperimentConfig
from .world import Draws, PublicRow, World, WorldLaw, mark, step


def spot_crossed(tape: tuple[PublicRow, ...], cfg: SpotExecutionConfig) -> bool:
    """Strictly causal dip trigger supporting fixed-return and vol-scaled z-score modes."""
    w = cfg.trigger_window
    if len(tape) <= w:
        return False
    drop = tape[-1].mark / tape[-1 - w].mark - 1.0
    if cfg.trigger_mode == "fixed_return":
        return drop <= cfg.trigger_return
    # Volatility-scaled z-score mode (regime-adaptive trigger).
    window_start = len(tape) - w
    if window_start < 5:
        return False
    pre_start = max(1, window_start - cfg.volatility_lookback)
    pre_returns = [
        tape[i].mark / tape[i - 1].mark - 1.0
        for i in range(pre_start, window_start)
    ]
    if len(pre_returns) < 4:
        return False
    pre_vol = sqrt(fmean(r * r for r in pre_returns))
    denom = pre_vol * sqrt(w)
    if denom <= 1e-12:
        return False
    zscore = drop / denom
    # Require both abnormal z-score and at least a tiny real drop to avoid flat-tape noise.
    return zscore <= cfg.trigger_zscore and drop <= -0.003


def execute_spot_trade(
    world: World,
    law: WorldLaw,
    draws: tuple[Draws, ...],
    allocation: float,
    cfg: SpotExecutionConfig,
) -> dict:
    """Buy ``allocation * cfg.max_size`` spot units with cash, hold, and unwind to cash."""
    if not isfinite(allocation):
        raise ValueError("spot allocation must be finite")
    if allocation < 0.0 or allocation > 1.0:
        raise ValueError(
            f"spot-only execution requires allocation in [0.0, 1.0], got {allocation}"
        )
    if allocation == 0.0:
        return {
            "pnl": 0.0,
            "filled": 0.0,
            "residual": 0.0,
            "hold_ticks": 0,
            "max_adverse_excursion": 0.0,
            "exit_reason": "cash",
        }
    if len(draws) < cfg.horizon + 1:
        raise ValueError("not enough draws to hold and unwind")
    if world.trader.units < -1e-12:
        raise ValueError("spot trader cannot hold negative inventory")

    # Isolate pure spot execution starting from current cash and zero borrowed inventory.
    start_cash = world.trader.cash
    start_units = world.trader.units
    target_buy = allocation * cfg.max_size
    fee_rate = cfg.fee_bps / 10_000.0
    fees = 0.0
    filled = 0.0
    entry_mark = mark(world, law)
    max_adverse = 0.0
    exiting = False
    exit_reason = "horizon"
    hold_ticks = 0

    for index, draw in enumerate(draws):
        if index == 0:
            order = target_buy
        elif not exiting and index < cfg.horizon:
            current_mark = mark(world, law)
            rel_move = current_mark / entry_mark - 1.0
            max_adverse = min(max_adverse, rel_move)
            if cfg.stop_loss_pct is not None and rel_move <= -cfg.stop_loss_pct:
                exiting = True
                exit_reason = "stop_loss"
                order = -(world.trader.units - start_units)
            elif cfg.take_profit_pct is not None and rel_move >= cfg.take_profit_pct:
                exiting = True
                exit_reason = "take_profit"
                order = -(world.trader.units - start_units)
            else:
                order = 0.0
        else:
            exiting = True
            held = world.trader.units - start_units
            if held <= 1e-12:
                break
            order = -held

        # Guard: never allow selling more than our bought spot units.
        if order < 0.0:
            max_sellable = max(0.0, world.trader.units - start_units)
            order = -min(-order, max_sellable)

        before_cash = world.trader.cash
        world, record = step(world, law, draw, order)
        fees += fee_rate * abs(world.trader.cash - before_cash)
        hold_ticks = index + 1
        if index == 0:
            filled = record.trader_trade
            if filled <= 1e-12:
                exit_reason = "unfilled"
                break
            entry_mark = record.public.mark
        else:
            rel_move = record.public.mark / entry_mark - 1.0
            max_adverse = min(max_adverse, rel_move)
            if exiting and (world.trader.units - start_units) <= 1e-12:
                break

    residual = world.trader.units - start_units
    pnl = world.trader.cash - start_cash - fees + residual * mark(world, law)
    return {
        "pnl": float(pnl),
        "filled": float(filled),
        "residual": float(residual),
        "hold_ticks": hold_ticks,
        "max_adverse_excursion": float(max_adverse),
        "exit_reason": exit_reason,
    }


class SpotStrategy:
    """Base interface for spot-only strategies returning an allocation in [0.0, 1.0]."""

    name = "spot_base"
    uses_hidden_state = False

    def decide_allocation(
        self, tape: tuple[PublicRow, ...], cfg: SpotExecutionConfig
    ) -> float:
        raise NotImplementedError


class SpotStateOracle(SpotStrategy):
    """Upper-bound benchmark knowing the hidden state, strictly limited to spot long/cash."""

    name = "spot_oracle_long_only"
    uses_hidden_state = True

    def __init__(self, rollouts: int = 12):
        self.rollouts = rollouts

    def decide_hidden_allocation(
        self,
        world: World,
        law: WorldLaw,
        remaining: int,
        cfg: SpotExecutionConfig,
        seed: int,
    ) -> float:
        rng = Random(f"mfsm-spot-oracle/{seed}")
        buy_total = 0.0
        for _ in range(self.rollouts):
            draws = tuple(Draws(rng.gauss(0.0, 1.0), rng.gauss(0.0, 1.0)) for _ in range(remaining))
            buy_total += execute_spot_trade(world, law, draws, 1.0, cfg)["pnl"]
        return 1.0 if buy_total > 0.0 else 0.0


def run_spot_episode(
    seed: int,
    strategies,
    cfg: SpotExecutionConfig = SpotExecutionConfig(),
    priors: Priors | None = None,
    episode: Episode | None = None,
) -> dict:
    """Run one paired spot-only episode with shared causal tape and post-decision noise."""
    priors = priors if priors is not None else replace(Priors(), trader_units=0.0)
    episode = episode or sample_episode(seed, priors)
    draws = draws_for(seed, priors.ticks)
    world = episode.world
    tape: tuple[PublicRow, ...] = ()
    trigger = None
    decision_index = None
    for index, draw in enumerate(draws):
        world, record = step(world, episode.law, draw)
        tape = tape + (record.public,)
        if trigger is None and spot_crossed(tape, cfg):
            trigger = len(tape) - 1
        if trigger is not None and len(tape) == trigger + 1 + cfg.decision_delay:
            decision_index = index
            break

    row: dict = {
        "seed": seed,
        "scenario": episode.scenario,
        "hidden": episode.hidden,
        "triggered": decision_index is not None,
    }
    remaining = draws[decision_index + 1:] if decision_index is not None else ()
    if decision_index is None or len(remaining) < cfg.horizon + cfg.unwind_slack:
        row["triggered"] = False
        return row

    marks = []
    probe = world
    for draw in remaining[:cfg.horizon]:
        probe, record = step(probe, episode.law, draw)
        marks.append(record.public.mark)

    row.update({
        "trigger_tick": tape[trigger].tick,
        "decision_tick": tape[-1].tick,
        "decision_mark": tape[-1].mark,
        "forward_return": marks[-1] / tape[-1].mark - 1.0,
        "value_gap_at_decision": world.value / tape[-1].mark - 1.0,
        "allocations": {},
        "pnl": {},
        "max_adverse": {},
    })
    for strategy in strategies:
        if strategy.uses_hidden_state:
            alloc = strategy.decide_hidden_allocation(
                world, episode.law, len(remaining), cfg, seed
            )
        else:
            alloc = strategy.decide_allocation(tape, cfg)
        result = execute_spot_trade(world, episode.law, remaining, alloc, cfg)
        row["allocations"][strategy.name] = float(alloc)
        row["pnl"][strategy.name] = result["pnl"]
        row["max_adverse"][strategy.name] = result["max_adverse_excursion"]
    return row
