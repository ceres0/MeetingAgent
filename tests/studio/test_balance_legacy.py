"""The oldest reference needs no imported model or newer parser."""

import pytest

from scripts.public_eval import balance_legacy, balance_wire


def test_legacy_adapter_is_limited_to_the_same_three_locked_locations():
    assert vars(balance_legacy.paths()) == {
        key: getattr(balance_wire, key) for key in ("HOME", "LOCK", "GRADE")
    }


def test_cannot_impersonate_the_oldest_release():
    with pytest.raises(ValueError, match="74f2b9b"):
        balance_legacy.run()
