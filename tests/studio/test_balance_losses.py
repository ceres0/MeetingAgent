import pytest

from scripts.public_eval import balance_ledger, balance_losses
from scripts.public_eval.enterprise_archive import load


def test_numeric_rejection_cannot_be_reattributed_to_a_semantic_check():
    groups = balance_ledger.load_results()[0]
    record = load(balance_losses.OUT)
    assert balance_losses.summary(groups, record["issues"]) == record
    assert len(record["issues"]) == 41 and len(record["added_by_candidate"]) == 15
    actions = list(record["issues"])
    actions[actions.index("unverified_number")] = "modality"
    with pytest.raises(ValueError, match="wrong stage"):
        balance_losses.summary(groups, actions)
    actions.pop()
    with pytest.raises(ValueError):
        balance_losses.summary(groups, actions)


def test_dont_read_claims_before_the_original_validation_succeeded():
    assert balance_losses.cause({"previous": "unverified_date"}, {}, 17) == "unverified_date"
    with pytest.raises(ValueError):
        balance_losses.cause({"previous": "invalid_response"}, {}, 17)
