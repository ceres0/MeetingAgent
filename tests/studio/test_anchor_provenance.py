"""Guard against leaks from rewired mock targets and punctuation-only copy tests."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from scripts.public_eval import anchor_provenance as audit
from scripts.public_eval import anchor_replay, anchor_service


def test_entry_point_restores_the_snapshot_on_errors(monkeypatch):
    runner = anchor_service.runner
    target, modes = runner.target, runner.MODES
    entered = []

    def attempt():
        assert runner.target is anchor_service.target
        assert runner.MODES is anchor_service.MODES
        assert runner.arm is anchor_service.arm
        assert runner.verify is anchor_service.check
        entered.append(True)
        raise ValueError("stop here")

    monkeypatch.setattr(anchor_service, "__version__", "1.70.0")
    monkeypatch.setattr(runner, "replay", attempt)
    with pytest.raises(ValueError, match="stop here"):
        anchor_replay.launch()
    assert entered == [True]
    assert runner.target is target and runner.MODES is modes
    assert anchor_service.patch is patch
    dummy = SimpleNamespace(a=1, b=2)
    with anchor_replay.ReplayPatch.multiple(dummy, a=5, b=7):
        assert dummy.a == 5 and dummy.b == 7
    assert dummy.a == 1 and dummy.b == 2


@pytest.mark.parametrize(
    "text", ["讲完了。现场提问2：请问进展", "現場提問三：關於成本", "觀眾：您好"]
)
def test_embedded_audience_preserves_input_but_flags_for_inspection(text):
    assert audit.flag(text) == "embedded"
    assert audit.flag("现场提问环节之后，我们进行了讨论。") == ""
    assert audit.flag("选择发言人A做我们的供应商") == "inspect_alias"
    assert audit.flag("发言人A介绍了供应商") == ""


def test_copy_attribution_is_a_diagnostic_not_a_proof():
    turns = [("提问方", "成交了多少？"), ("答复方", "今天完成销售1.5亿元。")]
    assert audit.copy_status("答复方说：「成交了多少？」", turns, [1]) == "cited"
    assert audit.copy_status("成交了多少？", turns, [2]) == "elsewhere"
    assert audit.copy_status("今天完成销售15亿元", turns, [2]) == "reworded"
    assert audit.copy_status("今天完成销售1.5亿元", turns, [2]) == "cited"
    assert audit.copy_status("今天未完成销售1.5亿元", turns, [2]) == "reworded"
    assert audit.copy_status("。", turns, [2]) == "reworded"
