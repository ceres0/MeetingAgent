import pytest

from meeting_agent.studio.minutes import local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document


def parse(text):
    m, parts = normalize(Intake(parts=[{"content": text}]))
    doc = document(m.model_dump(mode="json"), parts, [])
    return local_minutes(doc)


@pytest.mark.parametrize(
    "text",
    [
        "近年来，我们的社区发展得不错。",
        "接下来我们来看看议程，主要负责研发的是另一组。",
        "他从公司出来的时候有点晚了。",
        "陈晖：我来补充一点，其实我觉得这个安排很好。",
        "会议主席：我来回答一下记者提问。",
        "Speaker: When will they present the budget?",
        "Pat: We'll take a brief recess now.",
        "Robin: It will be much easier later.",
        "Robin: I will not send out the invitation.",
        "Robin: That will take a lot of effort.",
        "14:23:00 <MeetBot> Useful Commands: #action #agreed #topic",
        "13:45:56 <dev> #topic #action follow up",
    ],
)
def test_context_is_not_a_commitment(text):
    assert not parse(text)["actions"]


def test_log_marks_are_single_candidates_and_never_assign_the_chair_by_default():
    m = parse(
        "10:14:01 <n_dev> Here.\n10:14:02 <chair> #action n_dev to file an issue\n"
        "10:14:03 <chair> #action email the group\n10:14:04 <chair> #agreed Ship the patch"
    )
    assert [t["owner"] for t in m["actions"]] == ["n_dev", None]
    assert m["actions"][0]["text"] == "file an issue"
    assert [t["refs"] for t in m["decisions"]] == [["t4"]]


def test_distinguish_a_vote_from_a_reference_or_an_open_proposal():
    m = parse(
        "PROPOSED RESOLUTION: Use five stages.\nRESOLUTION: Use two stages.\n"
        "Decision: pending\nRosa: We discussed a possible decision.\n"
        "Rosa: The motion was approved."
    )
    assert [t["refs"] for t in m["decisions"]] == [["t2"], ["t5"]]
    assert m["proposals"][0]["refs"] == ["t1"]
    assert m["questions"][0]["refs"] == ["t3"]


def test_terse_assignments_need_an_action_or_explicit_marker():
    m = parse(
        "10:00:00 <chris> hello\n10:00:15 <chair> chris to send the survey\n"
        "10:00:20 <chair> #action chris and robin to discuss the plan\n"
        "10:00:21 <chair> #action chris and robin to discuss the plan"
    )
    assert [(a["owner"], a["refs"]) for a in m["actions"]] == [
        ("chris", ["t2"]),
        (None, ["t3", "t4"]),
    ]


def test_positive_and_group_assignments():
    m = parse(
        "Ava: I'll prepare the slides.\nBo: We will send the changes by 2026-12-29.\n"
        "顾明：我来修复播放错误。\n林辰：请李敏负责整理日志。"
    )
    assert [a["owner"] for a in m["actions"]] == ["Ava", None, "顾明", "李敏"]


@pytest.mark.parametrize(
    "text",
    [
        "Ava: I'll change the topic.",
        "Ava: I'll just share my screen.",
        "Ava: I'll try my best.",
        "Ava: I'll try to draft the report.",
        "Ava: I'll take a look at this.",
        "Ava: I'll do the same.",
        "Ava: I'll review that later.",
        "Ava: I'll fix the bug if I have time.",
    ],
)
def test_weak_english_statements_do_not_become_accepted_promises(text):
    result = parse(text)
    assert not result["actions"]
    if "screen" in text or "topic" in text:
        assert not result["review_cues"]


def test_specific_work_and_confirmed_undo_are_distinct():
    result = parse(
        "10:00:00 <Lin> I'll take a look at the performance patch tomorrow.\n"
        "10:00:05 <chair> #action: Lin to sign off the release\n"
        "10:00:10 <chair> #undo\n"
        "10:00:11 <opendevmeet> Removing item from minutes: #action : Lin to sign off the release"
    )
    assert [a["refs"] for a in result["actions"]] == [["t1"]]
    assert result["changes"][0]["refs"] == ["t2", "t3", "t4"]


def test_unacknowledged_or_mismatched_undo_cannot_hide_a_candidate():
    base = "10:00:00 <Lin> #action send patch\n10:00:05 <Lin> #undo"
    assert parse(base)["actions"]
    assert parse(base + "\n10:00:06 <Bo> Removing item from minutes: #action : send patch")[
        "actions"
    ]
    assert parse(base + "\n10:00:06 <MeetBot> Removing item from minutes: #action : another patch")[
        "actions"
    ]
