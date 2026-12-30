"""Use the same two reference versions and original 2 percentage point allowance."""

from unittest.mock import patch

from scripts.public_eval import anchor_gate as gate
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.turns_regression import ARMS, PANELS

BASES = gate.BASES
FIXED = gate.FIXED
METHODS = (*BASES, *ARMS, *FIXED, "recover_only", "new_strict", "exhaustive")


def decide(scores, yields, overlap, fees, regressions):
    require(set(METHODS) == set(overlap), "missing agreement slice")
    with patch.multiple(gate, ARMS=ARMS, PANELS=PANELS, METHODS=METHODS):
        return gate.decide(scores, yields, overlap, fees, regressions)
