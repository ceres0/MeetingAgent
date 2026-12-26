"""The source refinement uses only a complete immutable boundary DEV decision."""

import importlib.util
import json
from pathlib import Path

import pytest

from meeting_agent.boundary_evaluation import _serialize_arms, _source_hashes, default_arms
from meeting_agent.hybrid_evaluation import EvaluationProtocolError

SCRIPT = Path(__file__).parents[1] / "scripts/evaluate_source_refined.py"
SPEC = importlib.util.spec_from_file_location("source_refined_evaluation_runner", SCRIPT)
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


def fixture_selection(tmp_path):
    arms = default_arms("refined")
    grid = _serialize_arms(arms)
    dev_path = tmp_path / "dev.json"
    dev = {"split": "dev", "active_arms": list(arms),
           "meetings": [{"arms": {arm: {} for arm in arms}}],
           "summary": {arm: {"parent_macro_tolerant_f1": 1. if arm == "refined_discourse" else .5,
                             "parent_macro_window_diff": 0., "parent_macro_fragmentation_excess": 0.}
                       for arm in arms}}
    dev_path.write_text(json.dumps(dev))
    selection = {"configuration_family": "refined", "config_grid_sha256": runner.digest(grid),
                 "winner": "refined_discourse", "winner_config": grid["refined_discourse"],
                 "dev_report_path": str(dev_path), "dev_report_sha256": runner.file_hash(dev_path),
                 "source_code_sha256": _source_hashes("refined"), "selection_rule": [], "embedding_identity": {},
                 "test_report_path": str(tmp_path / "DO_NOT_READ_TEST.json")}
    path = tmp_path / "selection.json"
    path.write_text(json.dumps(selection))
    return path, selection


def test_complete_dev_selection_loads_without_reading_nonexistent_boundary_test(tmp_path):
    path, selection = fixture_selection(tmp_path)
    config, audit = runner.load_dev_config(path)
    assert config.transition_weight == .55
    assert config.semantic_backend == "embedding"
    assert audit["test_read"] is False
    assert "test_report_path" not in audit
    Path(selection["dev_report_path"]).write_text("tampered")
    with pytest.raises(EvaluationProtocolError, match="report changed"):
        runner.load_dev_config(path)


def test_selection_cannot_promote_a_profile_without_the_dev_objective(tmp_path):
    path, selection = fixture_selection(tmp_path)
    selection["winner"] = "refined_balanced"
    selection["winner_config"] = _serialize_arms(default_arms("refined"))["refined_balanced"]
    path.write_text(json.dumps(selection))
    with pytest.raises(EvaluationProtocolError, match="complete independent boundary DEV"):
        runner.load_dev_config(path)


def test_registration_rejects_refined_parameter_tuning_after_freeze():
    with pytest.raises(EvaluationProtocolError, match="differs from the frozen DEV winner"):
        runner.verify_registration({"protocol_version": runner.PROTOCOL,
            "protocol": {"chunking_config": runner.asdict(runner.CONFIG), "refined_config": {"target_parent_chars": 1000}},
            "dev_selection": {"winner_config": {"config": {"target_parent_chars": 3000}}}})
