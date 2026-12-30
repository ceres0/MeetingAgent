"""Rejected multi-turn output is never repaired or used as a valid statement."""

import json

import pytest

from scripts.public_eval import round_formats as audit


def sample(value):
    return {
        "status": "format",
        "payload": {"turns": [[f"t{i}", None, "演练"] for i in range(1, 9)]},
        "permitted_systems": [audit.sha((audit.POLICY + audit.QUESTION).encode())],
        "raw": value,
    }


def test_all_offered_refs_are_needed_and_never_silently_trimmed():
    def raw(refs):
        return sample(json.dumps({"items": [dict(text="未核实的内容", refs=refs)]}))

    refs = [f"t{i}" for i in range(1, 9)]
    assert audit.navigation(raw(refs)) == 8
    assert audit.navigation(raw(refs[:6])) == 6
    for bad in (refs[:5], refs[:6] + ["t9"], refs[:7] + ["t1"]):
        with pytest.raises(ValueError):
            audit.navigation(raw(bad))


def test_text_fragment_is_not_a_source_receipt_or_a_recoverable_claim():
    raw = sample('{"items":[{"text":"不完整","refs":["t1","t2","t3","t4","t5","t6"]}')
    assert audit.navigation(raw) == 0
    assert audit.inspect_request("format", [1240, 210, 0], 8) == "invalid_json_at_cap"
    assert audit.inspect_request("format", [1240, 210, 8], 8) == "over_citation_limit"


@pytest.mark.parametrize(
    ("state", "detail"),
    [
        ("format", [88, 209, 0]),
        ("format", [88, 75, 5]),
        ("format", [88, 75, 8]),
        ("empty", [88, 6, 6]),
        ("multiple", [88, 105, 7]),
        ("ok", [88, 211, 0]),
        ("ok", [88, True, 0]),
    ],
)
def test_reject_unobserved_failure_and_cost_shapes(state, detail):
    with pytest.raises(ValueError):
        audit.inspect_request(state, detail, 7)
