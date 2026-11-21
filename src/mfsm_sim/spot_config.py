"""Declarative, extensible configuration for spot-only MFSM experiments.

Defaults enforce long-only spot cash execution: no short selling, no leverage,
and no derivatives. Market dynamics remain configurable so liquidity shocks,
fire sales, slow-moving capital, and news regimes can be tested cleanly.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
import json
from math import isfinite
from pathlib import Path

from .scenarios import Priors


DEV_SEED_STOP = 1_000_000
VALID_TRIGGER_MODES = ("fixed_return", "volatility_zscore")
VALID_MARKET_PRESETS = ("mfsm_default", "spot_fire_sale", "slow_liquidity")


def _check_positive_int(name: str, value: int) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name} must be a positive integer")


def _check_nonnegative_int(name: str, value: int) -> None:
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")


def _check_seed_bounds(name: str, bounds: tuple[int, int]) -> None:
    if (not isinstance(bounds, (tuple, list)) or len(bounds) != 2
            or any(type(x) is not int for x in bounds)):
        raise ValueError(f"{name} must be a (start, stop) integer pair")
    start, stop = bounds
    if not 0 <= start < stop <= DEV_SEED_STOP:
        raise ValueError(f"{name} must lie inside development seeds [0, {DEV_SEED_STOP})")


@dataclass(frozen=True)
class SpotExecutionConfig:
    """Spot-only trade execution rules. Long-only and unlevered by default."""

    allow_short: bool = False
    trigger_mode: str = "fixed_return"
    trigger_window: int = 5
    trigger_return: float = -0.02
    trigger_zscore: float = -2.5
    volatility_lookback: int = 30
    decision_delay: int = 1
    horizon: int = 30
    max_size: float = 5.0
    fee_bps: float = 5.0
    unwind_slack: int = 10
    stop_loss_pct: float | None = None
    take_profit_pct: float | None = None

    def __post_init__(self) -> None:
        if type(self.allow_short) is not bool:
            raise ValueError("allow_short must be a boolean")
        if self.allow_short:
            raise ValueError("spot-only execution forbids short selling (allow_short must be False)")
        if self.trigger_mode not in VALID_TRIGGER_MODES:
            raise ValueError(f"trigger_mode must be one of {VALID_TRIGGER_MODES}")
        _check_positive_int("trigger_window", self.trigger_window)
        _check_positive_int("volatility_lookback", self.volatility_lookback)
        _check_nonnegative_int("decision_delay", self.decision_delay)
        _check_positive_int("horizon", self.horizon)
        _check_nonnegative_int("unwind_slack", self.unwind_slack)
        if not isfinite(self.trigger_return) or self.trigger_return >= 0:
            raise ValueError("trigger_return must be finite and negative")
        if not isfinite(self.trigger_zscore) or self.trigger_zscore >= 0:
            raise ValueError("trigger_zscore must be finite and negative")
        if not isfinite(self.max_size) or self.max_size <= 0:
            raise ValueError("max_size must be finite and positive")
        if not isfinite(self.fee_bps) or self.fee_bps < 0:
            raise ValueError("fee_bps must be finite and nonnegative")
        if self.stop_loss_pct is not None:
            if not isfinite(self.stop_loss_pct) or not 0 < self.stop_loss_pct < 1:
                raise ValueError("stop_loss_pct must lie in (0, 1)")
        if self.take_profit_pct is not None:
            if not isfinite(self.take_profit_pct) or self.take_profit_pct <= 0:
                raise ValueError("take_profit_pct must be finite and positive")


@dataclass(frozen=True)
class SpotMarketConfig:
    """Configurable market environment preserving liquidity and flow mechanics."""

    preset: str = "mfsm_default"
    ticks: int | None = None
    trader_cash: float = 100_000.0
    holder_count: int | None = None
    buyer_delay: tuple[int, int] | None = None
    noise_scale: tuple[float, float] | None = None
    informed_share: tuple[float, float] | None = None
    scenario_weights: tuple[float, ...] | None = None

    def __post_init__(self) -> None:
        if self.preset not in VALID_MARKET_PRESETS:
            raise ValueError(f"preset must be one of {VALID_MARKET_PRESETS}")
        if self.ticks is not None:
            _check_positive_int("ticks", self.ticks)
        if not isfinite(self.trader_cash) or self.trader_cash <= 0:
            raise ValueError("trader_cash must be finite and positive")
        if self.holder_count is not None:
            _check_nonnegative_int("holder_count", self.holder_count)

    def build_priors(self) -> Priors:
        """Build market Priors with spot-only trader inventory (zero pre-held units)."""
        base = Priors()
        if self.preset == "spot_fire_sale":
            # Pure spot redemption fire sales vs. permanent news (BIS 2024 / Wang 2026):
            # no leveraged margin holders; liquidity dumps drive temporary dislocations.
            base = replace(
                base,
                holder_count=0,
                scenario_weights=(0.45, 0.0, 0.45, 0.10),
                buyer_delay=(2, 10),
                anchor_speed=(0.15, 0.75),
                dump_units={
                    "NEWS": (0.0, 0.0),
                    "NEWS_CASCADE": (0.0, 0.0),
                    "LIQUIDITY": (25.0, 70.0),
                    "NULL": (0.0, 0.0),
                },
            )
        elif self.preset == "slow_liquidity":
            # Slower risk absorption and noisier gross churn (HBS Apr 2026):
            # longer episodes, slower outside buyers, higher round-trip noise.
            base = replace(
                base,
                ticks=300,
                shock_tick=(70, 120),
                buyer_delay=(4, 14),
                buyer_speed=(60.0, 350.0),
                noise_scale=(1.0, 3.5),
            )
        overrides: dict = {
            "trader_cash": float(self.trader_cash),
            # Zero starting units ensures the trader can never sell what it has not bought.
            "trader_units": 0.0,
        }
        if self.ticks is not None:
            overrides["ticks"] = self.ticks
        if self.holder_count is not None:
            overrides["holder_count"] = self.holder_count
        if self.buyer_delay is not None:
            overrides["buyer_delay"] = tuple(self.buyer_delay)
        if self.noise_scale is not None:
            overrides["noise_scale"] = tuple(self.noise_scale)
        if self.informed_share is not None:
            overrides["informed_share"] = tuple(self.informed_share)
        if self.scenario_weights is not None:
            overrides["scenario_weights"] = tuple(self.scenario_weights)
        return replace(base, **overrides)


@dataclass(frozen=True)
class SpotExperimentConfig:
    """Complete, JSON-serializable spot-only experiment specification."""

    name: str = "spot_research_v1"
    market: SpotMarketConfig = field(default_factory=SpotMarketConfig)
    execution: SpotExecutionConfig = field(default_factory=SpotExecutionConfig)
    fit_seeds: tuple[int, int] = (10_000, 13_000)
    calibration_seeds: tuple[int, int] = (15_000, 17_000)
    eval_seeds: tuple[int, int] = (0, 1_000)
    feature_groups: tuple[str, ...] = (
        "core_tape",
        "illusion_of_liquidity",
        "risk_absorption",
        "liquidity_recovery",
        "residual_stress",
    )
    conformal_alpha: float = 0.25
    oracle_rollouts: int = 12
    bootstrap_samples: int = 1000

    def __post_init__(self) -> None:
        if not self.name or not isinstance(self.name, str):
            raise ValueError("experiment name must be a nonempty string")
        _check_seed_bounds("fit_seeds", self.fit_seeds)
        _check_seed_bounds("calibration_seeds", self.calibration_seeds)
        _check_seed_bounds("eval_seeds", self.eval_seeds)
        ranges = (
            ("fit_seeds", self.fit_seeds),
            ("calibration_seeds", self.calibration_seeds),
            ("eval_seeds", self.eval_seeds),
        )
        for i, (left_name, left) in enumerate(ranges):
            for right_name, right in ranges[i + 1:]:
                if max(left[0], right[0]) < min(left[1], right[1]):
                    raise ValueError(f"{left_name} and {right_name} must not overlap")
        if not self.feature_groups:
            raise ValueError("feature_groups must be nonempty")
        if not isfinite(self.conformal_alpha) or not 0.01 <= self.conformal_alpha <= 0.5:
            raise ValueError("conformal_alpha must lie in [0.01, 0.5]")
        _check_positive_int("oracle_rollouts", self.oracle_rollouts)
        _check_positive_int("bootstrap_samples", self.bootstrap_samples)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> SpotExperimentConfig:
        market_raw = dict(data.get("market", {}))
        for tuple_key in ("buyer_delay", "noise_scale", "informed_share", "scenario_weights"):
            if market_raw.get(tuple_key) is not None:
                market_raw[tuple_key] = tuple(market_raw[tuple_key])
        exec_raw = dict(data.get("execution", {}))
        return cls(
            name=data.get("name", "spot_research_v1"),
            market=SpotMarketConfig(**market_raw),
            execution=SpotExecutionConfig(**exec_raw),
            fit_seeds=tuple(data.get("fit_seeds", (10_000, 13_000))),
            calibration_seeds=tuple(data.get("calibration_seeds", (15_000, 17_000))),
            eval_seeds=tuple(data.get("eval_seeds", (0, 1_000))),
            feature_groups=tuple(data.get("feature_groups", cls.feature_groups)),
            conformal_alpha=float(data.get("conformal_alpha", 0.25)),
            oracle_rollouts=int(data.get("oracle_rollouts", 12)),
            bootstrap_samples=int(data.get("bootstrap_samples", 1000)),
        )

    @classmethod
    def from_json(cls, path: Path | str) -> SpotExperimentConfig:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("spot experiment config JSON must be an object")
        return cls.from_dict(data)
