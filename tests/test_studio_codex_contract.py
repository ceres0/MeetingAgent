"""These schema checks do not require an installed SDK or live model access."""

import json

from meeting_agent.codex_transport import _restore_sparse_support, _strict_schema
from meeting_agent.schemas import ModelDraft


def test_strict_maps_preserve_field_provenance_and_nullable_members():
    strict = _strict_schema(ModelDraft.model_json_schema())
    fields = strict["$defs"]["ModelAction"]["properties"]["field_support"]
    assert "propertyNames" not in fields and not fields["additionalProperties"]
    assert "owner" in fields["required"] and "title" in fields["properties"]
    assert fields["properties"]["owner"]["anyOf"] == [
        {"$ref": "#/$defs/FieldSupport"},
        {"type": "null"},
    ]
    text = strict["$defs"]["ModelClaim"]["properties"]["field_support"]
    assert list(text["properties"]) == ["text"]


def test_only_strict_padding_is_removed_and_other_nulls_are_preserved():
    origin = {
        "action": {
            "due_date": None,
            "field_support": {
                "owner": {"origin": "meeting_inferred", "derivation": "第一人称"},
                "due_date": None,
                "unexpected": None,
            },
        }
    }
    actual = json.loads(_restore_sparse_support(json.dumps(origin)))
    assert actual["action"]["due_date"] is None
    assert actual["action"]["field_support"] == {
        "owner": origin["action"]["field_support"]["owner"],
        "unexpected": None,
    }
    assert _restore_sparse_support("invalid field_support") == "invalid field_support"
