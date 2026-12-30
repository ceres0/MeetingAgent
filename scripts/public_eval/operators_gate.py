"""Use the same two reference versions and original 2 percentage point allowance."""

from unittest.mock import patch

from scripts.public_eval import anchor_gate as gate
from scripts.public_eval import operators_service as service
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.operators_regression import ARMS, PANELS

BASES = gate.BASES
FIXED = (*gate.FIXED, "flat", "fixed_both", *service.FIXED, *service.SUPPORT, *service.REOPEN)
METHODS = tuple(mode for k, modes in service.MODES.items() if k != "delivery" for mode in modes)


def decide(scores, yields, overlap, fees, regressions):
    require(set(METHODS) == set(overlap), "missing agreement slice")
    with patch.multiple(gate, ARMS=ARMS, PANELS=PANELS, METHODS=METHODS):
        return gate.decide(scores, yields, overlap, fees, regressions)
