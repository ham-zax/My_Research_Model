"""Public-tape learning helpers for synthetic development diagnostics.

scikit-learn is imported only when fitting. Pickled models are trusted local
artifacts; never load a pickle obtained from an untrusted source.
"""

from dataclasses import dataclass
from math import isfinite
from pathlib import Path
import pickle

from .harness import TradeSpec, run_paired_episode
from .strategies import BuyDip, SellDip, tape_features


DEV_SEED_STOP = 1_000_000
FIXED_SETTINGS = {
    "learning_rate": 0.05,
    "max_iter": 150,
    "min_samples_leaf": 20,
    "random_state": 0,
    "early_stopping": False,
}
DEFAULT_CONFIG = {
    **FIXED_SETTINGS,
    "max_leaf_nodes": 8,
    "l2_regularization": 1.0,
    "no_trade_margin": 0.0,
}


def validate_development_seeds(seeds):
    """Materialize and validate all seeds before running any episode."""
    seeds = tuple(seeds)
    if any(type(seed) is not int or not 0 <= seed < DEV_SEED_STOP for seed in seeds):
        raise ValueError("only integer development seeds in [0, 1000000) are allowed")
    return seeds


class _CaptureBuy(BuyDip):
    def __init__(self):
        self.features = None

    def decide(self, tape, spec):
        self.features = tape_features(tape, spec)
        return super().decide(tape, spec)


def collect_training_rows(seeds, spec: TradeSpec = TradeSpec()):
    """Capture causal public features and both actual action P&Ls at triggers.

    Untriggered episodes have no decision row and are omitted. The harness's
    hidden and scenario metadata never enter the returned training data.
    """
    seeds = validate_development_seeds(seeds)
    rows = []
    for seed in seeds:
        capture = _CaptureBuy()
        result = run_paired_episode(seed, [capture, SellDip()], spec)
        if result["triggered"]:
            rows.append({
                "seed": seed,
                "features": capture.features,
                "buy_pnl": result["pnl"][capture.name],
                "sell_pnl": result["pnl"][SellDip.name],
            })
    return rows


def select_action(buy_pnl, sell_pnl, margin=0.0):
    """Argmax over flat, buy, sell; act only strictly above the margin."""
    if not all(isfinite(value) for value in (buy_pnl, sell_pnl, margin)) or margin < 0:
        raise ValueError("predictions must be finite and margin finite and nonnegative")
    action, value = max(((0, 0.0), (1, buy_pnl), (-1, sell_pnl)), key=lambda pair: pair[1])
    return action if value > margin else 0


@dataclass(frozen=True)
class FittedLearner:
    feature_names: tuple[str, ...]
    buy_model: object
    sell_model: object
    margin: float = 0.0
    fit_seed_range: tuple[int, int] | None = None
    selection_seed_range: tuple[int, int] | None = None
    trade_spec: TradeSpec | None = None

    def predict_pnls(self, features):
        """Pass only the ordered public feature vector to the fitted models."""
        return self.predict_pnls_many([features])[0]

    def predict_pnls_many(self, feature_rows):
        """Batch prediction for validation, using the same public feature order."""
        matrix = [[float(features[name]) for name in self.feature_names]
                  for features in feature_rows]
        if not all(isfinite(value) for values in matrix for value in values):
            raise ValueError("features must be finite")
        if not matrix:
            return []
        return [(float(buy), float(sell)) for buy, sell in zip(
            self.buy_model.predict(matrix), self.sell_model.predict(matrix)
        )]


def normalize_config(config):
    unknown = set(config) - set(DEFAULT_CONFIG)
    if unknown:
        raise ValueError(f"unknown learner configuration keys: {sorted(unknown)}")
    settings = {**DEFAULT_CONFIG, **config}
    if any(settings[key] != value for key, value in FIXED_SETTINGS.items()):
        raise ValueError("fixed learner settings must not be changed")
    if type(settings["max_leaf_nodes"]) is not int or settings["max_leaf_nodes"] < 2:
        raise ValueError("max_leaf_nodes must be an integer of at least two")
    for key in ("l2_regularization", "no_trade_margin"):
        if not isfinite(settings[key]) or settings[key] < 0:
            raise ValueError(f"{key} must be finite and nonnegative")
    return settings


def fit(rows, config):
    """Fit independent buy/sell P&L regressors; metadata is excluded from X."""
    rows = list(rows)
    if not rows:
        raise ValueError("at least one triggered training row is required")
    settings = normalize_config(config)
    feature_names = tuple(rows[0]["features"])
    forbidden = {"seed", "hidden", "scenario", "buy_pnl", "sell_pnl"}
    if not feature_names or any(not isinstance(name, str) or not name for name in feature_names):
        raise ValueError("public feature names must be nonempty strings")
    if forbidden.intersection(feature_names):
        raise ValueError("seed, hidden metadata and labels cannot be model features")
    matrix, buy_labels, sell_labels = [], [], []
    for row in rows:
        if set(row) - {"seed", "features", "buy_pnl", "sell_pnl"}:
            raise ValueError("training rows may contain only seed, features and action P&Ls")
        if "seed" in row:
            validate_development_seeds([row["seed"]])
        if set(row["features"]) != set(feature_names):
            raise ValueError("training rows must have identical feature names")
        values = [float(row["features"][name]) for name in feature_names]
        buy, sell = float(row["buy_pnl"]), float(row["sell_pnl"])
        if not all(isfinite(value) for value in (*values, buy, sell)):
            raise ValueError("features and P&L labels must be finite")
        matrix.append(values)
        buy_labels.append(buy)
        sell_labels.append(sell)
    try:
        from sklearn.ensemble import HistGradientBoostingRegressor
    except ImportError as exc:
        raise RuntimeError("fitting requires scikit-learn: run uv with --locked --extra eval") from exc
    margin = settings.pop("no_trade_margin")
    buy_model = HistGradientBoostingRegressor(**settings).fit(matrix, buy_labels)
    sell_model = HistGradientBoostingRegressor(**settings).fit(matrix, sell_labels)
    return FittedLearner(feature_names, buy_model, sell_model, margin)


def save_model(model: FittedLearner, path):
    with Path(path).open("xb") as stream:
        pickle.dump(model, stream, protocol=pickle.HIGHEST_PROTOCOL)


def load_model(path):
    """Load only a trusted local model artifact."""
    with Path(path).open("rb") as stream:
        model = pickle.load(stream)
    if not isinstance(model, FittedLearner):
        raise ValueError("artifact is not an MFSM flexible learner")
    return model
