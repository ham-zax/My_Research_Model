"""Spot-only, long-only trading strategies and 2024–2026 research models.

Every strategy returns a cash allocation in [0.0, 1.0]:
  - 0.0 means stay in spot cash (abstain / veto)
  - (0.0, 1.0] means buy that fraction of max_size with cash, never shorting.

Implements:
  - SpotCash & SpotBuyDip baselines
  - SpotLiquidityRuleBouncer (transparent rule using 2026 liquidity & recovery clues)
  - SpotMetaBouncer (two-stage meta-labeling cash veto)
  - SpotConformalBouncer (Conformalized Quantile Regression veto & conformal
    fractional sizing inspired by Romano 2019, Kato 2024, and arXiv:2608.01494)
"""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil, isfinite
from statistics import fmean

from .scenarios import Priors
from .spot_config import SpotExecutionConfig
from .spot_features import extract_spot_features
from .spot_harness import SpotStrategy, run_spot_episode
from .world import PublicRow


FIXED_GBDT_SETTINGS = {
    "learning_rate": 0.05,
    "max_iter": 150,
    "max_leaf_nodes": 16,
    "min_samples_leaf": 20,
    "l2_regularization": 1.0,
    "random_state": 0,
    "early_stopping": False,
}


class SpotCash(SpotStrategy):
    name = "spot_cash"

    def decide_allocation(self, tape: tuple[PublicRow, ...], cfg: SpotExecutionConfig) -> float:
        return 0.0


class SpotBuyDip(SpotStrategy):
    name = "spot_buy_dip"

    def decide_allocation(self, tape: tuple[PublicRow, ...], cfg: SpotExecutionConfig) -> float:
        return 1.0


class SpotLiquidityRuleBouncer(SpotStrategy):
    """Transparent, zero-ML spot bouncer built from 2026 liquidity clues.

    Buys a dip ONLY when:
      1. Heavy net selling drove the drop (forced/liquidity pressure, not quiet repricing)
      2. Selling burst is tapering off or price is stabilizing off the low
      3. Net directional flow is substantial relative to gross noise churn.
    Otherwise abstains to spot cash.
    """

    name = "spot_rule_bouncer"

    def __init__(
        self,
        min_flow_per_drop: float = 5.0,
        min_sell_burst_decay: float = 0.0,
        min_net_to_gross: float = 0.25,
    ):
        self.min_flow_per_drop = min_flow_per_drop
        self.min_sell_burst_decay = min_sell_burst_decay
        self.min_net_to_gross = min_net_to_gross

    def decide_allocation(self, tape: tuple[PublicRow, ...], cfg: SpotExecutionConfig) -> float:
        feats = extract_spot_features(
            tape,
            cfg,
            groups=("core_tape", "illusion_of_liquidity", "risk_absorption", "liquidity_recovery"),
        )
        if (
            feats["flow_per_drop"] >= self.min_flow_per_drop
            and feats["net_to_gross_ratio"] >= self.min_net_to_gross
            and (
                feats["sell_burst_decay"] >= self.min_sell_burst_decay
                or feats["price_stabilization"] >= 0.25
            )
        ):
            return 1.0
        return 0.0


class _CaptureSpotBuy(SpotStrategy):
    name = "_capture_spot_buy"

    def __init__(self, groups: tuple[str, ...]):
        self.groups = groups
        self.features: dict[str, float] | None = None

    def decide_allocation(self, tape: tuple[PublicRow, ...], cfg: SpotExecutionConfig) -> float:
        self.features = extract_spot_features(tape, cfg, groups=self.groups)
        return 1.0


def collect_spot_rows(
    seeds,
    cfg: SpotExecutionConfig,
    priors: Priors,
    groups: tuple[str, ...],
) -> list[dict]:
    """Capture causal public features and realized spot buy P&L for triggered episodes."""
    rows = []
    for seed in seeds:
        capture = _CaptureSpotBuy(groups)
        result = run_spot_episode(seed, [capture], cfg, priors)
        if result["triggered"]:
            rows.append({
                "seed": seed,
                "features": capture.features,
                "buy_pnl": result["pnl"][capture.name],
                "max_adverse": result["max_adverse"][capture.name],
                "scenario": result["scenario"],
            })
    return rows


def _feature_matrix(rows: list[dict], feature_names: tuple[str, ...]) -> list[list[float]]:
    matrix = [[float(row["features"][name]) for name in feature_names] for row in rows]
    if not all(isfinite(v) for row in matrix for v in row):
        raise ValueError("all feature values must be finite")
    return matrix


def _finite_sample_quantile(values: list[float], level: float) -> float:
    """Split-conformal finite-sample quantile at rank ceil((n+1)*level)/n."""
    if not values:
        raise ValueError("calibration set must be nonempty")
    ordered = sorted(values)
    n = len(ordered)
    rank = min(n, max(1, ceil((n + 1) * level)))
    return float(ordered[rank - 1])


@dataclass(frozen=True)
class FittedSpotConformalModel:
    """Leakage-safe conformal bundle fitted on fit_seeds and calibrated on calibration_seeds."""

    feature_names: tuple[str, ...]
    feature_groups: tuple[str, ...]
    mean_model: object
    low_model: object
    high_model: object
    downside_model: object
    conformal_alpha: float
    interval_correction: float
    downside_correction: float
    calibration_coverage: float
    calibration_downside_coverage: float
    calibration_mean_width: float
    fit_rows: int
    calibration_rows: int

    def predict_bundle(self, features: dict[str, float]) -> dict[str, float]:
        row = [[float(features[name]) for name in self.feature_names]]
        if not all(isfinite(v) for v in row[0]):
            raise ValueError("features must be finite")
        mean_pred = float(self.mean_model.predict(row)[0])
        raw_low = float(self.low_model.predict(row)[0])
        raw_high = float(self.high_model.predict(row)[0])
        raw_down = float(self.downside_model.predict(row)[0])
        low = min(raw_low, raw_high) - self.interval_correction
        high = max(raw_low, raw_high) + self.interval_correction
        downside_bound = raw_down - self.downside_correction
        half_width = max(1e-6, 0.5 * (high - low))
        return {
            "mean_pnl": mean_pred,
            "interval_low": low,
            "interval_high": high,
            "downside_bound": downside_bound,
            "half_width": half_width,
        }


def fit_spot_conformal_model(
    fit_rows: list[dict],
    calibration_rows: list[dict],
    feature_groups: tuple[str, ...],
    conformal_alpha: float = 0.25,
    gbdt_overrides: dict | None = None,
) -> FittedSpotConformalModel:
    """Fit mean + quantile regressors on fit_rows, then calibrate strictly on calibration_rows."""
    if not fit_rows or not calibration_rows:
        raise ValueError("both fit_rows and calibration_rows must be nonempty")
    try:
        from sklearn.ensemble import HistGradientBoostingRegressor
    except ImportError as exc:
        raise RuntimeError(
            "fitting requires scikit-learn: run with uv run --locked --extra eval"
        ) from exc

    feature_names = tuple(fit_rows[0]["features"])
    x_fit = _feature_matrix(fit_rows, feature_names)
    y_fit = [float(r["buy_pnl"]) for r in fit_rows]

    params = {**FIXED_GBDT_SETTINGS, **(gbdt_overrides or {})}
    mean_model = HistGradientBoostingRegressor(loss="squared_error", **params).fit(x_fit, y_fit)
    low_model = HistGradientBoostingRegressor(
        loss="quantile", quantile=conformal_alpha / 2.0, **params
    ).fit(x_fit, y_fit)
    high_model = HistGradientBoostingRegressor(
        loss="quantile", quantile=1.0 - conformal_alpha / 2.0, **params
    ).fit(x_fit, y_fit)
    downside_model = HistGradientBoostingRegressor(
        loss="quantile", quantile=conformal_alpha, **params
    ).fit(x_fit, y_fit)

    # Strictly out-of-sample split-conformal calibration on calibration_rows.
    x_cal = _feature_matrix(calibration_rows, feature_names)
    y_cal = [float(r["buy_pnl"]) for r in calibration_rows]
    cal_low = low_model.predict(x_cal)
    cal_high = high_model.predict(x_cal)
    cal_down = downside_model.predict(x_cal)

    interval_scores = [
        max(min(lo, hi) - y, y - max(lo, hi))
        for lo, hi, y in zip(cal_low, cal_high, y_cal)
    ]
    downside_scores = [float(d - y) for d, y in zip(cal_down, y_cal)]

    q_interval = _finite_sample_quantile(interval_scores, 1.0 - conformal_alpha)
    q_downside = _finite_sample_quantile(downside_scores, 1.0 - conformal_alpha)

    in_interval = [
        (min(lo, hi) - q_interval) <= y <= (max(lo, hi) + q_interval)
        for lo, hi, y in zip(cal_low, cal_high, y_cal)
    ]
    above_downside = [(d - q_downside) <= y for d, y in zip(cal_down, y_cal)]
    widths = [max(0.0, (max(lo, hi) + q_interval) - (min(lo, hi) - q_interval))
              for lo, hi in zip(cal_low, cal_high)]

    return FittedSpotConformalModel(
        feature_names=feature_names,
        feature_groups=feature_groups,
        mean_model=mean_model,
        low_model=low_model,
        high_model=high_model,
        downside_model=downside_model,
        conformal_alpha=conformal_alpha,
        interval_correction=q_interval,
        downside_correction=q_downside,
        calibration_coverage=fmean(in_interval),
        calibration_downside_coverage=fmean(above_downside),
        calibration_mean_width=fmean(widths),
        fit_rows=len(fit_rows),
        calibration_rows=len(calibration_rows),
    )


class SpotMetaVeto(SpotStrategy):
    """Standard two-stage meta-labeling veto: buy full spot size if expected P&L > margin."""

    def __init__(self, model: FittedSpotConformalModel, margin: float = 0.5, name: str = "spot_meta_veto"):
        self.model = model
        self.margin = margin
        self.name = name

    def decide_allocation(self, tape: tuple[PublicRow, ...], cfg: SpotExecutionConfig) -> float:
        feats = extract_spot_features(tape, cfg, groups=self.model.feature_groups)
        pred = self.model.predict_bundle(feats)
        return 1.0 if pred["mean_pnl"] > self.margin else 0.0


class SpotConformalVeto(SpotStrategy):
    """Conservative conformal lower-bound bouncer (Kato 2024 / FinAbstain spirit).

    Abstains to cash unless BOTH expected net P&L clears ``mean_margin`` AND
    the calibrated conformal downside bound clears ``downside_floor``.
    """

    def __init__(
        self,
        model: FittedSpotConformalModel,
        mean_margin: float = 0.5,
        downside_floor: float = -1.0,
        name: str = "spot_conformal_veto",
    ):
        self.model = model
        self.mean_margin = mean_margin
        self.downside_floor = downside_floor
        self.name = name

    def decide_allocation(self, tape: tuple[PublicRow, ...], cfg: SpotExecutionConfig) -> float:
        feats = extract_spot_features(tape, cfg, groups=self.model.feature_groups)
        pred = self.model.predict_bundle(feats)
        if pred["mean_pnl"] > self.mean_margin and pred["downside_bound"] >= self.downside_floor:
            return 1.0
        return 0.0


class SpotConformalKelly(SpotStrategy):
    """Conformal uncertainty-scaled long-only spot sizing (arXiv:2608.01494).

    Scales spot cash deployment smoothly in [0.0, 1.0]:
      - 0.0 (cash) if expected P&L <= margin or downside bound breaches floor
      - Otherwise proportional to expected_pnl / conformal_half_width, capped at 1.0.
    """

    def __init__(
        self,
        model: FittedSpotConformalModel,
        mean_margin: float = 0.5,
        downside_floor: float = -3.0,
        kelly_scale: float = 1.0,
        min_allocation: float = 0.15,
        name: str = "spot_conformal_kelly",
    ):
        self.model = model
        self.mean_margin = mean_margin
        self.downside_floor = downside_floor
        self.kelly_scale = kelly_scale
        self.min_allocation = min_allocation
        self.name = name

    def decide_allocation(self, tape: tuple[PublicRow, ...], cfg: SpotExecutionConfig) -> float:
        feats = extract_spot_features(tape, cfg, groups=self.model.feature_groups)
        pred = self.model.predict_bundle(feats)
        if pred["mean_pnl"] <= self.mean_margin or pred["downside_bound"] < self.downside_floor:
            return 0.0
        # Signal-to-conformal-uncertainty ratio, strictly clipped to [0.0, 1.0] spot cash.
        raw = self.kelly_scale * (pred["mean_pnl"] / pred["half_width"])
        if raw < self.min_allocation:
            return 0.0
        return min(1.0, max(0.0, float(raw)))
