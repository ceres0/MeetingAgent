"""Cost comparisons use exactly the same rows in a balanced order."""

from copy import deepcopy

import pytest

from scripts.public_eval import round_cost as cost
from scripts.public_eval import round_losses as losses


@pytest.mark.parametrize("chosen", ["previous", "responsive", "restricted", "cautious"])
def test_cyclic_order_and_paired_latency(chosen):
    arms = cost.methods(chosen)
    values = {arm: 1200 - 100 * j for j, arm in enumerate(arms)}
    blocks = []
    for k in range(len(arms)):
        trial = []
        for i in range(11):
            seq = cost.order(arms, i, k)
            trial.append([[values[m] + i * 500 + k * 23, 300 + j] for j, m in enumerate(seq)])
        blocks.append(trial)
    data = cost.unroll(blocks, 11, arms)
    for i in range(11):
        for pos in range(len(arms)):
            assert {cost.order(arms, i, k)[pos] for k in range(len(arms))} == set(arms)
    result = cost.stats(data, list(range(11)))["results"]
    assert result["responsive"]["wall"]["paired_ms"] == dict(p50=-0.1, p95=-0.1, p99=-0.1)
    assert result["uniform"]["cpu"]["paired_ms"]["p95"] == 0
    with pytest.raises(ValueError):
        cost.unroll(blocks[:-1], 11, arms)
    corrupt = deepcopy(blocks)
    corrupt[0][0][0] = [0, -10]
    with pytest.raises(ValueError):
        cost.unroll(corrupt, 11, arms)
    with pytest.raises(ValueError):
        cost.unroll(blocks, 12, arms)


def test_unsupported_method_cannot_share_a_receipt():
    with pytest.raises(ValueError):
        cost.methods("new_strict")


def test_whole_reply_failure_is_not_a_semantic_block():
    row = dict(previous="stop", old="pass", label="A", other="R", state="unverified_number")
    found = losses.reasons([row], "previous", ["unverified_number"])
    assert found["new_since_early"] == {"unverified_number": 1}
    assert not found["shared_false"]
    for why in (None, "condition", "unverified_date"):
        with pytest.raises(ValueError):
            losses.reasons([row], "previous", [why])
    with pytest.raises(ValueError):
        losses.reasons([row | {"previous": "pass"}], "previous", ["condition"])
