"""Anonymous evidence review. Use synthetic text only."""

import json

import pytest

from scripts.public_eval.reading_kit import bundle, translate


@pytest.fixture
def material():
    first = [
        ("model-a", "not for export", "ok", "答复甲"),
        ("model-b", "never expose", "ok", "答复乙"),
    ]
    missing = [
        ("model-a", "not for export", "bad", ""),
        ("model-b", "never expose", "ok", "答复丙"),
    ]
    pairs = [
        (["company-hidden", "原发言"], first),
        (["company-hidden", "同文"], first[:1] * 2),
        (["company-hidden", "缺答"], missing),
    ]
    return bundle(pairs, {"input": "x" * 64}, "market")


def test_hide_labels_and_restore_exact_order(material):
    data, mapping = material
    serialized = json.dumps(data)
    assert not any(
        s in serialized for s in ("model-", "company-hidden", "not for export", "never expose")
    )
    codes = list("TAUUXC")
    votes = {"id": data["id"], "labels": [codes[k] for k in mapping]}
    assert translate(data, mapping, votes) == codes
    with pytest.raises(ValueError):
        translate(data, mapping, votes | {"id": "wrong"})
    with pytest.raises(ValueError):
        translate(data, mapping, votes | {"text": "not allowed"})


@pytest.mark.parametrize("codes", ["TAUAXC", "TAUUAC", "XA UUXC", "TAUUX", "TAUUX?"])
def test_invalid_votes_fail_closed(material, codes):
    data, mapping = material
    tags = [codes[i] for i in mapping if i < len(codes)]
    with pytest.raises(ValueError):
        translate(data, mapping, {"id": data["id"], "labels": tags})
