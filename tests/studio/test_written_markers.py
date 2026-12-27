"""Written notes are not spoken attributions. Check candidate, review and reference roles."""

from pathlib import Path

import pytest

from meeting_agent.studio.minutes import local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document
from meeting_agent.studio.written import preview_speakers

ROOT = "/v1/studio"
SAMPLE = Path(__file__).resolve().parents[2] / "data/examples/studio-markers.md"


def parse(text, fmt="text", edits=None):
    m, parts = normalize(Intake(parts=[{"format": fmt, "content": text}]))
    d = document(m.model_dump(mode="json"), parts, edits or [])
    return preview_speakers(m, parts), d, local_minutes(d)


def test_decision_draft_and_two_different_ambiguities_have_separate_references():
    roster, d, v = parse(SAMPLE.read_text("utf-8"))
    assert roster == d["speakers"] == {}
    assert [(a["owner"], a["refs"]) for a in v["actions"]] == [("mira", ["t4"])]
    assert v["actions"][0]["from_marker"]
    assert [(a["ref"], a["kind"]) for a in v["written_checks"]] == [
        ("t5", "written_multiple"),
        ("t6", "written_owner"),
    ]
    assert v["questions"][0]["refs"] == ["t7"]
    assert v["changes"][0]["refs"] == ["t8"]
    assert [r["refs"] for r in v["decisions"]] == [["t3"]]
    assert not v["review_cues"] and not v.get("request_cues")


@pytest.mark.parametrize(
    "text",
    [
        "- AI @jane: send the report.",
        "* AI: @jane to send the report.",
        "1. **Action item:** @jane: send the report.",
        "+ TODO (@jane): send the report.",
        "  - **AI** @jane will send the report.",
    ],
)
def test_single_leading_account_and_clear_verb_preserve_the_task_and_the_source(text):
    _, d, v = parse(text)
    assert v["actions"] == [
        {
            "text": "send the report.",
            "owner": "jane",
            "from_marker": True,
            "refs": ["t1"],
            "due_date": None,
            "due_raw": None,
            "condition": None,
        }
    ]
    assert d["turns"][0]["quote"].strip() == text.strip()


@pytest.mark.parametrize(
    "line,reason",
    [
        ("- AI @dev and @page: draft the note", "written_multiple"),
        ("- AI @dev: send notes to @page.", "written_multiple"),
        ("- AI @dev: send the report if possible", "written_uncertain"),
        ("- AI @dev: do not send the report", "written_uncertain"),
        ("- TODO: send the report?", "written_uncertain"),
        ("- TODO: contact @page about testing", "written_owner"),
        ("- AI @dev: the delivery date", "written_owner"),
        ("AI: @dev will send the report to @qa.", "written_ambiguous"),
        ("AI: @dev will send the report.", "written_ambiguous"),
    ],
)
def test_questions_ambiguous_actors_and_bare_ai_labels_do_not_assign(line, reason):
    _, d, v = parse(line)
    assert not v["actions"]
    assert v["written_checks"][0]["kind"] == reason
    assert not v["review_cues"] and not v.get("request_cues")
    assert all("owner" not in item for item in v["written_checks"])
    if line.startswith("AI:"):
        assert d["turns"][0]["speaker"] == "AI"


@pytest.mark.parametrize(
    "text",
    [
        "AI will change the meeting industry.",
        "AI: Here are the findings.",
        "- AI adoption was discussed.",
        "- AI safety: open questions.",
        "## Action items",
        "- TODO:",
        "- AI @nora:",
        "- TODO: ~~update the test~~",
        "- Decision: should we submit the request?",
        "- AI @nora: check the log. ✅",
    ],
)
def test_plain_ai_statements_headings_and_closed_lines_are_not_active_tasks(text):
    _, _, m = parse(text)
    assert not m["actions"]
    assert not m["decisions"]


def test_speaker_and_correction_precedence_are_not_lost():
    raw = "- AI @jo: write the checklist."
    _, d, v = parse(
        raw, edits=[{"kind": "text", "target": "t1", "value": "Task withdrawn.", "revision": 1}]
    )
    assert not v["actions"] and d["turns"][0]["quote"] == raw
    vtt = (
        "WEBVTT\n\n00:00:00.000 --> 00:00:02.000\n<v Speaker 1>- AI @jo: write the checklist.</v>\n"
    )
    names, _, m = parse(vtt, "vtt")
    assert "Speaker 1" in names and not m.get("written_checks")
    assert not any(a.get("from_marker") for a in m["actions"])


def test_summary_marks_uncertain_decisions_without_recasting_them_as_final():
    _, _, data = parse("Decision: The client SHOULD support a second option.")
    assert not data["decisions"]
    assert data["questions"][0]["decision_marker"]
    assert "SHOULD" in data["questions"][0]["text"]


def test_review_strips_only_a_leading_explicit_list_and_keeps_the_evidence():
    text = "- AI @lee and @jo: compare the two retry logs."
    _, d, m = parse(text)
    assert m["written_checks"][0]["text"] == "compare the two retry logs."
    assert d["turns"][0]["text"] == text
    assert (
        parse("- TODO: Ask @lee to join the review.")[2]["written_checks"][0]["text"]
        == "Ask @lee to join the review."
    )


def test_synthetic_boundaries_for_group_assignment_finished_work_and_clear_markers():
    from scripts.public_eval.marker_controls import measure

    counts = measure()
    assert sum(v for k, v in counts.items() if k.endswith("_promoted")) == 0
    assert counts["clear"] == counts["action"] == counts["owner"] == 6
    assert counts["groups"] == 7 and counts["group_owner"] == 0
