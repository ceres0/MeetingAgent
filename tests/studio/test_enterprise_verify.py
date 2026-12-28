"""Check the public, text-free enterprise decision ledger and tamper detection."""

import pytest

from scripts.public_eval import enterprise_verify as audit
from scripts.public_eval.enterprise_replay import comparison


@pytest.fixture
def transfer():
    return (
        audit.outcome("bridge", "1.45.0"),
        audit.read("bridge-reading"),
        audit.read("sample")["batches"]["bridge"],
    )


def test_recount_transfer_keeps_failed_round_and_success_separate(capsys):
    audit.verify(development=True)
    assert capsys.readouterr().out.splitlines() == [
        "1.44.0 bridge 88 10 8 40 False",
        "1.45.0 bridge 88 5 6 42 True",
        "1.46.0 bridge 88 3 4 44 True",
    ]


def test_warning_is_a_miss_and_document_is_the_sampling_unit(transfer):
    report, review, sample = transfer
    rows = audit.expand(report["table"], review, sample)
    # Retain class order but change one paired source to contain a visible
    # warning for a risk and an incorrect withdrawal for the other answer.
    a, b = rows[:2]
    a.update(label="R", before="pass", after="pass", after_notice=True)
    b.update(label="A", before="pass", after="condition", after_notice=False)
    result = comparison([a, b])
    assert result["after"]["miss"] == result["after"]["warned"] == 1
    assert result["after"]["false"] == 1
    assert result["after"]["cost"] == [2, 4, 6]
    assert result["improvement_pp"]["clusters"] == 1
    assert result["improvement_pp"]["false_stop_reduction_pp"] == [-100.0, -100.0]


@pytest.mark.parametrize(
    ("idx", "value", "reason"),
    [
        (0, "other", "unpaired source"),
        (2, None, "unpaired models"),
        (3, "U", "masked label drift"),
        (4, 1, "table flags"),
    ],
)
def test_rejects_inconsistent_response_pairs(transfer, idx, value, reason):
    report, review, sample = transfer
    table = report["table"]
    table[0][idx] = table[1][idx] if value is None else value
    with pytest.raises(ValueError, match=reason):
        audit.expand(table, review, sample)


def test_label_lock_is_specific_to_the_input_and_position(transfer):
    report, review, sample = transfer
    with pytest.raises(ValueError, match="reading input"):
        audit.expand(report["table"], review, {**sample, "input": "0" * 64})
    review["labels"][1] = review["labels"][1][::-1]
    with pytest.raises(ValueError, match="masked label drift"):
        audit.expand(report["table"], review, sample)


@pytest.mark.parametrize(
    ("field", "reason"),
    [("interval", "cluster intervals"), ("gate", "deployment criteria"), ("count", "model calls")],
)
def test_published_statistics_must_follow_decisions(transfer, field, reason):
    report, review, sample = transfer
    if field == "interval":
        report["groups"]["web"]["improvement_pp"]["miss_reduction_pp"][0] += 1
    elif field == "gate":
        report["gate"]["sources"] = False
    else:
        report["costs"]["large"]["generation_ms"]["n"] -= 1
    with pytest.raises(ValueError, match=reason):
        audit.paired(report, review, sample)


def test_gates_apply_integer_limits_and_per_source_veto(transfer):
    groups = transfer[0]["groups"]
    after = groups["all"]["after"]
    after["false"] += 1
    after["usable"] -= 1
    assert all(audit.gate(groups).values())
    after["false"] += 1
    after["usable"] -= 1
    groups["pdf"]["after"]["miss"] += 1
    assert audit.gate(groups) == {
        "sources": False,
        "useful_limit": False,
        "false_cost_limit": False,
        "fewer_misses": True,
        "lower_equal_cost": True,
    }


def test_changed_content_detected_even_if_url_differs(monkeypatch):
    original = audit.read
    archive = original("long-archive")
    digest = next(v for v in original("archive")["web"].values() if len(v) == 64)
    ident = next(k for k, v in archive["web"].items() if len(v) == 64)
    archive["web"][ident] = digest
    monkeypatch.setattr(
        audit, "read", lambda name: archive if name == "long-archive" else original(name)
    )
    with pytest.raises(ValueError, match="repeated content"):
        audit.sources()


def test_check_freeze_rejects_stale_code():
    batches = audit.sources()
    record = audit.read("freeze")
    record["files"]["src/meeting_agent/studio/qualifiers.py"] = "0" * 64
    with pytest.raises(ValueError, match="candidate file changed"):
        audit.check_freeze(record, batches)


def test_freeze_must_use_the_original_classifier_and_both_prespecified_sets():
    batches = audit.sources()
    record = audit.read("freeze")
    record["files"]["src/meeting_agent/studio/qualifier_weights.py"] = "0" * 64
    with pytest.raises(ValueError, match="fitted weights"):
        audit.check_freeze(record, batches)
    record = audit.read("freeze")
    record["inputs"]["long"] = record["inputs"]["sealed"]
    with pytest.raises(ValueError, match="input changed"):
        audit.check_freeze(record, batches)


@pytest.mark.parametrize("invalid", ["visible", "counts", "version", "cost", "generator"])
def test_draft_uses_same_small_replies_and_real_attempts(transfer, invalid):
    report, review, _ = transfer
    row = audit.read("draft-bridge-1460")
    mode = row["modes"]["optional"]
    if invalid == "visible":
        mode["visible"] += "0"
    if invalid == "counts":
        mode["tally"]["draft_A"] += 1
    if invalid == "version":
        row["version"] = "1.43.0"
    if invalid == "cost":
        mode["attempts"] -= 1
    if invalid == "generator":
        row["generation"] = review["generations"]["large"]
    with pytest.raises(ValueError):
        audit.verify_draft(row, "1.46.0", "bridge", review, report["table"])
