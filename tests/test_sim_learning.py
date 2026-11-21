from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import subprocess
import sys
import types

import pytest

from mfsm_sim import learning
from mfsm_sim.harness import TradeSpec, run_paired_episode
from mfsm_sim.strategies import BuyDip, SellDip, tape_features
from mfsm_sim.world import PublicRow


ROOT = Path(__file__).resolve().parents[1]


def training_cli():
    spec = spec_from_file_location("train_mfsm_sim_flexible", ROOT / "scripts/train_mfsm_sim_flexible.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def tiny_rows():
    return [{"seed": index, "features": {"drop": -index / 1000, "sell_flow": index % 7},
             "buy_pnl": index % 9 - 4.0, "sell_pnl": index % 5 - 3.0}
            for index in range(80)]


class ConstantPredictor:
    def __init__(self, value):
        self.value = value

    def predict(self, matrix):
        return [self.value] * len(matrix)


def test_capture_uses_public_causal_tape_and_actual_accounting_labels(monkeypatch):
    captured = []

    def spy(tape, spec):
        captured.append(tape)
        return tape_features(tape, spec)

    monkeypatch.setattr(learning, "tape_features", spy)
    spec = TradeSpec(trigger_return=1.0)
    rows = learning.collect_training_rows([2, 11], spec)
    assert len(rows) == 2
    for row, tape in zip(rows, captured):
        assert set(row) == {"seed", "features", "buy_pnl", "sell_pnl"}
        assert all(type(item) is PublicRow for item in tape)
        reference = run_paired_episode(row["seed"], [BuyDip(), SellDip()], spec)
        assert tape[-1].tick == reference["decision_tick"]
        assert len(tape) == reference["decision_tick"]
        assert row["features"] == tape_features(tape, spec)
        assert row["buy_pnl"] == reference["pnl"][BuyDip.name]
        assert row["sell_pnl"] == reference["pnl"][SellDip.name]
        # Impact and fees make the sell label more than an inverted buy label.
        assert row["sell_pnl"] != -row["buy_pnl"]


def test_untriggered_episodes_have_no_training_row():
    assert learning.collect_training_rows([2], TradeSpec(trigger_return=-0.99)) == []


@pytest.mark.parametrize("bad", [-1, 1_000_000, 2_000_000, 1.5, True])
def test_seed_guard_precedes_any_episode(monkeypatch, bad):
    def forbidden(*args, **kwargs):
        pytest.fail("seed guard must run before any simulation")

    monkeypatch.setattr(learning, "run_paired_episode", forbidden)
    with pytest.raises(ValueError, match="development seeds"):
        learning.collect_training_rows([0, bad])
    row = tiny_rows()[0]
    row["seed"] = bad
    with pytest.raises(ValueError, match="development seeds"):
        learning.fit([row], {})


def test_fitted_inputs_exclude_seed_and_labels(monkeypatch):
    instances = []

    class SpyRegressor:
        def __init__(self, **settings):
            self.settings = settings
            instances.append(self)

        def fit(self, matrix, labels):
            self.matrix, self.labels = matrix, labels
            return self

        def predict(self, matrix):
            self.prediction_matrix = matrix
            return [3.0]

    fake = types.ModuleType("sklearn.ensemble")
    fake.HistGradientBoostingRegressor = SpyRegressor
    monkeypatch.setitem(sys.modules, "sklearn.ensemble", fake)
    rows = tiny_rows()[:2]
    rows[1]["features"] = {"sell_flow": 9, "drop": -0.1}
    fitted = learning.fit(rows, {"no_trade_margin": 0.5})
    assert fitted.feature_names == ("drop", "sell_flow")
    assert len(instances) == 2
    assert instances[0].matrix == [[0.0, 0.0], [-0.1, 9.0]]
    assert instances[0].labels == [row["buy_pnl"] for row in rows]
    assert instances[1].labels == [row["sell_pnl"] for row in rows]
    assert instances[0].settings["random_state"] == 0
    assert instances[0].settings["early_stopping"] is False
    assert "no_trade_margin" not in instances[0].settings
    assert fitted.predict_pnls({"drop": -0.03, "sell_flow": 5, "hidden": 999}) == (3.0, 3.0)
    assert instances[0].prediction_matrix == [[-0.03, 5.0]]


def test_fixed_random_state_is_deterministic_and_pickle_roundtrips(tmp_path):
    pytest.importorskip("sklearn")
    rows = tiny_rows()
    first = learning.fit(rows, {"max_leaf_nodes": 8, "l2_regularization": 1})
    second = learning.fit(rows, {"max_leaf_nodes": 8, "l2_regularization": 1})
    predictions = [first.predict_pnls(row["features"]) for row in rows[::10]]
    assert predictions == [second.predict_pnls(row["features"]) for row in rows[::10]]
    path = tmp_path / "model.pkl"
    learning.save_model(first, path)
    loaded = learning.load_model(path)
    assert loaded.feature_names == first.feature_names
    assert loaded.predict_pnls(rows[0]["features"]) == predictions[0]
    with pytest.raises(FileExistsError):
        learning.save_model(second, path)


@pytest.mark.parametrize("buy,sell,margin,expected", [
    (-1, -2, 0, 0), (0, 0, 0, 0), (1, 1, 0, 1), (1, 2, 0, -1),
    (0.5, 0.4, 0.5, 0), (0.6, 0.4, 0.5, 1), (0.1, 0.2, 0.5, 0),
])
def test_margin_and_flat_ties(buy, sell, margin, expected):
    assert learning.select_action(buy, sell, margin) == expected


def test_imports_and_public_strategies_work_without_sklearn():
    code = f"""
import builtins
import sys
sys.path.insert(0, {str(ROOT / 'src')!r})
original = builtins.__import__
def guarded(name, *args, **kwargs):
    if name == 'sklearn' or name.startswith('sklearn.'):
        raise ImportError('optional dependency unavailable')
    return original(name, *args, **kwargs)
builtins.__import__ = guarded
from mfsm_sim import harness, learning, strategies, world
assert strategies.BuyDip().decide((), harness.TradeSpec()) == 1
try:
    learning.fit([{{'features': {{'drop': -0.1}}, 'buy_pnl': 1, 'sell_pnl': -2}}], {{}})
except RuntimeError as exc:
    assert '--extra eval' in str(exc)
else:
    raise AssertionError('fitting should need the optional dependency')
"""
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("kind", ["metadata", "feature_metadata", "features", "nonfinite", "fixed"])
def test_fit_rejects_invalid_data_or_configuration(kind):
    row = tiny_rows()[0]
    config = {}
    if kind == "metadata":
        row["hidden"] = {"value": 10}
    elif kind == "feature_metadata":
        row["features"]["scenario"] = 1
    elif kind == "features":
        row["features"] = {}
    elif kind == "nonfinite":
        row["buy_pnl"] = float("nan")
    else:
        config = {"random_state": 10}
    with pytest.raises(ValueError):
        learning.fit([row], config)


def test_declared_configuration_budget_and_flat_validation():
    cli = training_cli()
    assert len(cli.CONFIGURATIONS) == 12
    assert len({(config["max_leaf_nodes"], config["l2_regularization"])
                for config in cli.CONFIGURATIONS}) == 6
    diagnostics = cli.validation_diagnostics(tiny_rows()[:2], [(-1, -1), (-1, -1)], 0, 3)
    assert diagnostics["mean_pnl"] == diagnostics["mean_pnl_all_episodes"] == 0
    assert diagnostics["action_counts"] == {"flat": 2, "buy": 0, "sell": 0}


@pytest.mark.parametrize("arguments,reason", [
    (["--fit-start", "1000000"], "development seeds"),
    (["--fit-count", "0"], "counts must be positive"),
    (["--validation-start", "10000"], "must not overlap"),
])
def test_cli_guards_before_collecting(tmp_path, monkeypatch, capsys, arguments, reason):
    cli = training_cli()
    monkeypatch.setattr(cli, "collect_training_rows", lambda *args: pytest.fail("guard failed"))
    monkeypatch.setattr(sys, "argv", ["train", "--output", str(tmp_path / "new"), *arguments])
    with pytest.raises(SystemExit):
        cli.main()
    assert reason in capsys.readouterr().err
    assert not (tmp_path / "new").exists()


def test_cli_refuses_existing_directory_before_training(tmp_path, monkeypatch, capsys):
    cli = training_cli()
    marker = tmp_path / "preserved"
    marker.write_text("existing result")
    monkeypatch.setattr(cli, "collect_training_rows", lambda *args: pytest.fail("guard failed"))
    monkeypatch.setattr(sys, "argv", ["train", "--output", str(tmp_path)])
    with pytest.raises(SystemExit):
        cli.main()
    assert "new directory" in capsys.readouterr().err
    assert marker.read_text() == "existing result"


def test_cli_reuses_six_model_pairs_and_records_twelve_trials(tmp_path, monkeypatch, capsys):
    cli = training_cli()
    fits = []
    seeds_seen = []

    def collect(seeds, spec):
        seeds_seen.append(tuple(seeds))
        return [{"seed": seed, "features": {"drop": -0.03},
                 "buy_pnl": 2.0, "sell_pnl": -1.0} for seed in seeds]

    def fake_fit(rows, config):
        fits.append(config)
        return learning.FittedLearner(("drop",), ConstantPredictor(0.25), ConstantPredictor(-1))

    monkeypatch.setattr(cli, "collect_training_rows", collect)
    monkeypatch.setattr(cli, "fit", fake_fit)
    output = tmp_path / "new"
    monkeypatch.setattr(sys, "argv", ["train", "--output", str(output), "--fit-start", "10",
                                      "--fit-count", "2", "--validation-start", "20",
                                      "--validation-count", "2"])
    cli.main()
    capsys.readouterr()
    report = json.loads((output / "training_report.json").read_text())
    assert seeds_seen == [(10, 11), (20, 21)]
    assert len(fits) == report["model_pair_fit_count"] == 6
    assert report["configuration_count"] == len(report["configurations"]) == 12
    assert report["chosen_configuration_index"] == 0
    assert report["chosen_validation"]["mean_pnl"] == 2.0
    assert report["configurations"][1]["validation"]["mean_pnl"] == 0.0
    assert learning.load_model(output / "model.pkl").margin == 0
