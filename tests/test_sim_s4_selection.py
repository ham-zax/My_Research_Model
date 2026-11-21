from dataclasses import replace
from importlib.util import module_from_spec, spec_from_file_location
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip("numpy")

from mfsm_sim.filter import FilterConfig, MFSMTrader, action_from_expected_pnl
from mfsm_sim.harness import Strategy, TradeSpec, run_paired_episode
from mfsm_sim.scenarios import Priors
from mfsm_sim.strategies import BuyDip, SellDip


ROOT = Path(__file__).resolve().parents[1]


def load_script(name):
    spec = spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


selector = load_script("select_mfsm_sim_s4")
runner = load_script("run_mfsm_sim_edge")


def tiny_config(**overrides):
    settings = dict(n_particles=8, state_particles=2, rollouts=2, method="smc2",
                    backend="numpy", move_interval=20, global_move_prob=0.35,
                    shared_stratum_draws=True, disagreement_bounds=(0.35, 0.65),
                    mark_band=0.0025, volume_band=3.0, signed_volume_band=3.0,
                    seed=0)
    settings.update(overrides)
    return FilterConfig(**settings)


class FakeTrader:
    def __init__(self, config, priors):
        self.config = config
        self.last_diagnostics = None

    def decide(self, tape, spec):
        self.last_diagnostics = {
            "buy_expected_pnl": 1.0, "sell_expected_pnl": -1.0,
            "p_buy_beats_sell": 0.0, "not_identified": False,
            "structural_ess": 4.0, "maximum_structure_weight": 0.25,
        }
        return 1


class VetoedBuy(Strategy):
    name = "actual_veto"

    def __init__(self, selector_strategy):
        self.selector = selector_strategy

    def decide(self, tape, spec):
        return int(self.selector.decide(tape, spec) == 1)


def s4_config():
    trial = {"configuration_index": 3, "band": [0.0025, 3.0], "rollouts": 4,
             "global_move_prob": 0.35, "margin": 0.5}
    return selector.build_s4_config(trial, TradeSpec(), Priors(),
                                    selector.SELECTION_SEEDS, selector.PILOT_SEEDS,
                                    selector.source_hashes())


def test_declared_grid_has_four_filters_and_twelve_configurations():
    assert len(selector.PRIMARY_GRID) == len(selector.FALLBACK_GRID) == 4
    assert selector.MARGINS == (0.0, 0.5, 1.0)
    primary = [selector.build_filter_config(*entry) for entry in selector.PRIMARY_GRID]
    assert [(c.mark_band, c.volume_band, c.rollouts, c.global_move_prob)
            for c in primary] == [
        (0.0025, 3.0, 4, 0.35), (0.0025, 3.0, 8, 0.35),
        (0.0015, 2.0, 4, 0.35), (0.0015, 2.0, 8, 0.35)]
    for config in primary:
        assert (config.n_particles, config.state_particles, config.method,
                config.backend, config.shared_stratum_draws,
                config.disagreement_bounds, config.seed) == (
            200, 8, "smc2", "numpy", True, (0.35, 0.65), 0)
        assert config.volume_band == config.signed_volume_band
    fallback = [selector.build_filter_config(*entry) for entry in selector.FALLBACK_GRID]
    assert [(c.rollouts, c.global_move_prob) for c in fallback] == [
        (4, 0.35), (4, 0.5), (4, 0.35), (4, 0.5)]


def test_action_rule_gates_identification_then_margin():
    bounds = (0.35, 0.65)
    assert action_from_expected_pnl(2.0, -1.0, 0.34, 0.0, bounds) == (1, False)
    assert action_from_expected_pnl(2.0, -1.0, 0.35, 0.0, bounds) == (0, True)
    assert action_from_expected_pnl(2.0, -1.0, 0.65, 0.0, bounds) == (0, True)
    assert action_from_expected_pnl(2.0, -1.0, 0.66, 0.0, bounds) == (1, False)
    assert action_from_expected_pnl(1.0, -1.0, 0.0, 1.0, bounds) == (0, False)
    assert action_from_expected_pnl(1.0001, -1.0, 0.0, 1.0, bounds) == (1, False)
    assert action_from_expected_pnl(-1.0, -2.0, 0.0, 0.0, bounds) == (0, False)
    assert action_from_expected_pnl(0.0, 0.0, 0.0, 0.0, bounds) == (0, False)
    assert action_from_expected_pnl(1.0, 1.0, 0.0, 0.0, bounds) == (1, False)
    assert action_from_expected_pnl(-1.0, 2.0, 0.0, 0.0, bounds) == (-1, False)


@pytest.mark.parametrize("seed", (2, 3))
def test_cached_margins_match_direct_trader_and_harness(seed):
    spec, priors = TradeSpec(), Priors()
    item = selector.episode_inputs(seed, spec, priors)
    assert item is not None
    base = tiny_config()
    trader = MFSMTrader(base, priors)
    trader.decide(item["tape"], spec)
    diagnostics = trader.last_diagnostics
    for margin in selector.MARGINS:
        action, not_identified = action_from_expected_pnl(
            diagnostics["buy_expected_pnl"], diagnostics["sell_expected_pnl"],
            diagnostics["p_buy_beats_sell"], margin, base.disagreement_bounds)
        direct = MFSMTrader(replace(base, margin=margin), priors)
        row = run_paired_episode(seed, [BuyDip(), SellDip(), direct], spec, priors)
        assert row["actions"]["S4_mfsm"] == action
        expected = (row["pnl"]["S1_buy_dip"] if action == 1
                    else row["pnl"]["S2_sell_dip"] if action == -1 else 0.0)
        assert row["pnl"]["S4_mfsm"] == expected
        assert direct.last_diagnostics["not_identified"] == not_identified


def test_episode_inputs_reuse_paired_buy_and_sell_outcomes():
    seed = 2
    spec, priors = TradeSpec(), Priors()
    item = selector.episode_inputs(seed, spec, priors)
    row = run_paired_episode(seed, [BuyDip(), SellDip()], spec, priors)
    assert item["buy_pnl"] == row["pnl"]["S1_buy_dip"]
    assert item["sell_pnl"] == row["pnl"]["S2_sell_dip"]
    assert item["tape"][-1].tick == row["decision_tick"]


def test_validation_metrics_include_flats_and_tail():
    records = [
        {"seed": 0, "buy_pnl": 2.0, "sell_pnl": -1.0, "buy": 1.0, "sell": -1.0,
         "probability": 0.0, "not_identified": False, "structural_ess": 4.0,
         "maximum_structure_weight": 0.25},
        {"seed": 1, "buy_pnl": -2.0, "sell_pnl": 1.0, "buy": -1.0, "sell": 1.0,
         "probability": 1.0, "not_identified": False, "structural_ess": 4.0,
         "maximum_structure_weight": 0.25},
        {"seed": 2, "buy_pnl": 5.0, "sell_pnl": -5.0, "buy": 0.0, "sell": 0.0,
         "probability": 0.0, "not_identified": False, "structural_ess": 4.0,
         "maximum_structure_weight": 0.25},
    ]
    metrics = selector.validation_metrics(records, 0.0, (0.35, 0.65), episodes=6)
    assert metrics["mean_pnl"] == 1.0
    assert metrics["mean_pnl_all_episodes"] == 0.5
    assert metrics["trade_rate"] == 2 / 3
    assert metrics["action_counts"] == {"flat": 1, "buy": 1, "sell": 1}
    assert metrics["cvar_5pct"] == 0.0
    assert metrics["worst_pnl"] == 0.0


def test_tie_break_keeps_first_declared_configuration():
    trials = [{"configuration_index": index, "validation": {"mean_pnl": 1.0}}
              for index in range(3)]
    assert selector.choose_configuration(trials) == 0
    trials[2]["validation"]["mean_pnl"] = 1.5
    assert selector.choose_configuration(trials) == 2


def test_pilot_threshold_is_strict_and_selects_fallback_grid():
    assert not selector.pilot_fallback_used(1800.0, 1800.0)
    assert selector.pilot_fallback_used(1800.1, 1800.0)
    assert selector.choose_grid({"fallback_used": False}) == ("primary", selector.PRIMARY_GRID)
    assert selector.choose_grid({"fallback_used": True}) == ("fallback", selector.FALLBACK_GRID)


def test_pilot_projects_wall_time_and_flags_fallback(monkeypatch):
    monkeypatch.setattr(selector, "episode_inputs",
                        lambda seed, spec, priors: {"seed": seed, "tape": (),
                                                    "buy_pnl": 0.0, "sell_pnl": 0.0})
    monkeypatch.setattr(selector, "MFSMTrader", FakeTrader)
    times = iter([0.0, 20.0, 20.0, 40.0])
    monkeypatch.setattr(selector, "perf_counter", lambda: next(times))
    pilot = selector.run_pilot(range(10), TradeSpec(), Priors(), 1800.0)
    assert [item["seconds"] for item in pilot["filters"]] == [20.0, 20.0]
    assert pilot["projected_1000_episode_seconds"] == 2000.0
    assert pilot["fallback_used"] is True


def test_selector_rejects_non_development_seeds():
    with pytest.raises(ValueError):
        selector.validate_development_seeds([1_000_000])
    with pytest.raises(ValueError):
        selector.validate_development_seeds([-1])
    assert selector.validate_development_seeds([0, 999_999]) == (0, 999_999)


def test_run_selection_declares_twelve_trials_and_uses_first_tie(monkeypatch):
    monkeypatch.setattr(selector, "MFSMTrader", FakeTrader)
    inputs = [{"seed": 15000, "tape": (), "buy_pnl": 2.0, "sell_pnl": -1.0}]
    trials, chosen, timing = selector.run_selection(
        inputs, selector.PRIMARY_GRID, TradeSpec(), Priors(), episodes=1, tape_seconds=0.4)
    assert len(trials) == 12
    assert [trial["margin"] for trial in trials] == [0.0, 0.5, 1.0] * 4
    assert [trial["validation"]["mean_pnl"] for trial in trials] == [2.0, 2.0, 0.0] * 4
    assert chosen == 0
    assert timing["common_tape_seconds"] == 0.4
    assert len(timing["filters"]) == 4
    assert timing["filters"][0]["attributed_seconds"] >= 0.1
    assert timing["chosen_filter_index"] == 0
    assert timing["gate_failed"] is False


def test_selection_timing_flags_gate_failure():
    filters = [selector.build_filter_config(*entry) for entry in selector.FALLBACK_GRID]
    trials = [{"configuration_index": index, "filter_index": index // 3,
               "validation": {"mean_pnl": 0.0}} for index in range(12)]
    timing = selector.selection_timing(filters, [100.0] * 4, 40.0, 300, 0, trials)
    assert timing["filters"][0]["attributed_seconds"] == 110.0
    assert timing["filters"][0]["projected_1000_episode_seconds"] == 110.0 / 300 * 1000
    assert timing["chosen_projected_1000_episode_seconds"] == 110.0 / 300 * 1000
    assert timing["gate_failed"] is False
    timing = selector.selection_timing(filters, [600.0] * 4, 0.0, 300, 0, trials)
    assert timing["gate_failed"] is True


def test_recorded_pilot_preserves_phase_one_measurement():
    assert selector.PILOT_RESULT["fallback_used"] is True
    assert selector.PILOT_RESULT["projected_1000_episode_seconds"] == 2140.247814997565
    assert [item["band"] for item in selector.PILOT_RESULT["filters"]] == [
        [0.0025, 3.0], [0.0015, 2.0]]
    assert selector.choose_grid(selector.PILOT_RESULT) == ("fallback", selector.FALLBACK_GRID)


def test_selector_refuses_existing_output_before_work(tmp_path, monkeypatch, capsys):
    marker = tmp_path / "preserved"
    marker.write_text("existing result")
    monkeypatch.setattr(selector, "collect_inputs",
                        lambda *args, **kwargs: pytest.fail("guard failed"))
    monkeypatch.setattr(sys, "argv", ["select", "--output", str(tmp_path)])
    with pytest.raises(SystemExit):
        selector.main()
    assert "new directory" in capsys.readouterr().err
    assert marker.read_text() == "existing result"


def test_selector_writes_pilot_report_and_config(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(selector, "collect_inputs", lambda *args, **kwargs: [
        {"seed": 15000, "tape": (), "buy_pnl": 2.0, "sell_pnl": -1.0}])
    monkeypatch.setattr(selector, "MFSMTrader", FakeTrader)
    output = tmp_path / "new"
    monkeypatch.setattr(sys, "argv", ["select", "--output", str(output)])
    selector.main()
    capsys.readouterr()
    assert (output / "pilot.json").is_file()
    report = json.loads((output / "selection_report.json").read_text())
    config = json.loads((output / "s4_config.json").read_text())
    assert report["configuration_count"] == 12
    assert report["chosen_configuration_index"] == 0
    assert report["grid"] == "fallback"
    assert report["pilot"]["projected_1000_episode_seconds"] == 2140.247814997565
    assert report["timing"]["gate_failed"] is False
    assert config["selection_timing"]["gate_failed"] is False
    assert config["selection_report_sha256"] == hashlib.sha256(
        (output / "selection_report.json").read_bytes()).hexdigest()
    assert config["selection_seed_range"] == [15000, 15300]
    assert config["pilot_seed_range"] == [20000, 20010]


def test_selector_pilot_only_writes_pilot_and_stops(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(selector, "collect_inputs",
                        lambda *args, **kwargs: pytest.fail("selection must not run"))
    output = tmp_path / "pilot"
    monkeypatch.setattr(sys, "argv", ["select", "--output", str(output), "--pilot-only"])
    selector.main()
    capsys.readouterr()
    pilot = json.loads((output / "pilot.json").read_text())
    assert pilot["projected_1000_episode_seconds"] == 2140.247814997565
    assert pilot["fallback_used"] is True
    assert not (output / "selection_report.json").exists()


def test_s4_config_records_provenance_and_seed_ranges():
    config = s4_config()
    assert config["selection_seed_range"] == [15000, 15300]
    assert config["pilot_seed_range"] == [20000, 20010]
    assert config["configuration_count"] == 12
    assert config["chosen_configuration_index"] == 3
    assert config["filter_config"]["margin"] == 0.5
    assert config["filter_config"]["rollouts"] == 4
    assert set(config["source_sha256"]) == set(selector.SOURCE_FILES)
    assert all(len(value) == 64 for value in config["source_sha256"].values())


def test_selector_config_round_trips_through_runner_validation(tmp_path):
    path = tmp_path / "s4_config.json"
    path.write_text(json.dumps(s4_config()))
    loaded = runner.load_s4_config(path)
    filter_config = runner.validate_s4_config(loaded, range(0, 10), TradeSpec(), Priors())
    assert filter_config.margin == 0.5
    assert filter_config.mark_band == 0.0025
    assert filter_config.disagreement_bounds == (0.35, 0.65)


@pytest.mark.parametrize("mutation, message", [
    (lambda c: c.__setitem__("status", "final"), "development diagnostic"),
    (lambda c: c["trade_spec"].__setitem__("horizon", 10), "trade spec"),
    (lambda c: c.__setitem__("selection_seed_range", [0, 10]), "overlap"),
    (lambda c: c.__setitem__("pilot_seed_range", [0, 10]), "overlap"),
    (lambda c: c["source_sha256"].__setitem__("src/mfsm_sim/filter.py", "0" * 64),
     "hash mismatch"),
    (lambda c: c["source_sha256"].__setitem__("../outside.py", "0" * 64),
     "missing source file"),
    (lambda c: c.pop("source_sha256"), "must record source hashes"),
    (lambda c: c["filter_config"].__setitem__("method", "nested"), "SMC2"),
    (lambda c: c["filter_config"].__setitem__("n_particles", 0), "filter settings are invalid"),
    (lambda c: c.__setitem__("margin", 0.25), "margin"),
    (lambda c: c["priors"].__setitem__("scenario_weights", [1.0, 0.0, 0.0, 0.0]), "priors"),
])
def test_runner_rejects_stale_or_mismatched_s4_config(tmp_path, mutation, message):
    config = s4_config()
    mutation(config)
    path = tmp_path / "s4_config.json"
    path.write_text(json.dumps(config))
    with pytest.raises(SystemExit, match=message):
        runner.validate_s4_config(runner.load_s4_config(path), range(0, 10),
                                  TradeSpec(), Priors())


def test_runner_reports_s4_intervals_capture_veto_and_secondary(tmp_path, monkeypatch, capsys):
    config = s4_config()
    config["filter_config"].update(n_particles=8, state_particles=2, rollouts=1)
    path = tmp_path / "s4_config.json"
    path.write_text(json.dumps(config))
    model_path = tmp_path / "model.pkl"
    model_path.write_bytes(b"stub")
    model = SimpleNamespace(trade_spec=TradeSpec(), fit_seed_range=(10000, 15000),
                            selection_seed_range=(15000, 20000), margin=0.0,
                            predict_pnls=lambda features: (1.0, -1.0))
    monkeypatch.setattr("mfsm_sim.learning.load_model", lambda path: model)
    output = tmp_path / "run" / "result.json"
    monkeypatch.setattr(sys, "argv", [
        "run", "--start", "0", "--count", "5", "--oracle-rollouts", "1",
        "--flexible-model", str(model_path), "--s4-config", str(path),
        "--risk-control", "--secondary-start", "2", "--output", str(output)])
    runner.main()
    capsys.readouterr()
    result = json.loads(output.read_text())
    assert result["triggered"] >= 1
    assert "S4_mfsm" in result["all"]
    assert set(result["all"]["S4_mfsm"]["paired_minus"]) == {
        "S0_flat", "S1_buy_dip", "S3_flow_rule", "S5_flexible", "S6_state_oracle"}
    assert "S1_vetoed_by_S4_mfsm" in result["all"]
    assert isinstance(result["capture_ratio_s4_over_s6"], float)
    assert result["s4_diagnostics"]["episodes"] == result["triggered"]
    detail_seeds = [entry["seed"] for entry in result["s4_diagnostics"]["episodes_detail"]]
    assert result["secondary"]["seed_start"] == 2
    assert result["secondary"]["episodes"] == sum(seed >= 2 for seed in detail_seeds)
    assert len(result["s4_config_sha256"]) == 64


def test_s4_veto_matches_executed_strategy():
    seed = 2
    spec, priors = TradeSpec(), Priors()
    trader = MFSMTrader(tiny_config(), priors)
    row = run_paired_episode(seed, [BuyDip(), trader, VetoedBuy(trader)], spec, priors)
    assert row["triggered"]
    (name,) = runner.add_vetoed_strategies([row], [trader.name])
    assert row["actions"][name] == row["actions"]["actual_veto"]
    assert row["pnl"][name] == row["pnl"]["actual_veto"]


def test_s4_diagnostics_aggregate_actions_and_moves():
    def diagnostic(action, not_identified, ess, weight, attempts, accepts):
        return {
            "action": action, "not_identified": not_identified,
            "p_buy_beats_sell": 0.1, "buy_expected_pnl": 2.0,
            "sell_expected_pnl": -1.0, "structural_ess": ess,
            "minimum_structural_ess": ess / 2, "maximum_structure_weight": weight,
            "unique_structural_particles": 4, "particle_diversity": 4,
            "resampling_count": 1,
            "posterior_scenario_weights": {"NEWS": 0.5, "NULL": 0.5},
            "move_attempts": attempts, "move_accepts": accepts,
            "accepted_structure_changes": 3, "replay_transition_count": 100,
        }

    diagnostics = {
        0: diagnostic(1, False, 4.0, 0.3,
                      {"retained_auxiliary": 10, "fresh_auxiliary": 2},
                      {"retained_auxiliary": 8, "fresh_auxiliary": 1}),
        1: diagnostic(0, True, 2.0, 0.5,
                      {"retained_auxiliary": 10, "fresh_auxiliary": 2},
                      {"retained_auxiliary": 8, "fresh_auxiliary": 1}),
    }
    summary = runner.summarize_s4_diagnostics(diagnostics)
    assert summary["episodes"] == 2
    assert summary["not_identified_count"] == 1
    assert summary["action_counts"] == {"sell": 0, "flat": 1, "buy": 1}
    assert summary["mean_structural_ess"] == 3.0
    assert summary["minimum_structural_ess"] == 1.0
    assert summary["structural_ess_below_two_count"] == 0
    assert summary["move_attempts"] == {"fresh_auxiliary": 4, "retained_auxiliary": 20}
    assert summary["move_accepts"] == {"fresh_auxiliary": 2, "retained_auxiliary": 16}
    assert summary["mean_posterior_scenario_weights"] == {"NEWS": 0.5, "NULL": 0.5}
    assert summary["accepted_structure_changes"] == 6
    assert summary["replay_transition_count"] == 200
    assert [entry["seed"] for entry in summary["episodes_detail"]] == [0, 1]


def test_capture_ratio_handles_zero_oracle_mean():
    summary = {"S4_mfsm": {"mean_pnl": 3.0}, "S6_state_oracle": {"mean_pnl": 6.0}}
    assert runner.capture_ratio(summary) == 0.5
    summary["S6_state_oracle"]["mean_pnl"] = 0.0
    assert runner.capture_ratio(summary) is None
    assert runner.capture_ratio({}) is None
