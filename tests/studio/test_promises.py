from meeting_agent.studio.minutes import local_minutes
from meeting_agent.studio.promises import review_cues
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document


def make(lines):
    source, parts = normalize(
        Intake(parts=[{"content": "\n".join("Speaker 1: " + line for line in lines)}])
    )
    return document(source.model_dump(mode="json"), parts, [])


def test_spoken_commitment_prompt_has_no_task_fields_or_assignee():
    d = make(["Well I 'll send you the revised report tomorrow .", "Okay."])
    result = local_minutes(d)
    assert result["review_cues"] == [{"ref": "t1"}]
    assert result["actions"] == []


def test_uncertain_negated_and_completed_work_does_not_fill_review_panel():
    d = make(
        [
            "We'll see.",
            "I will not send the report tomorrow.",
            "I said I'll send it but I already sent it.",
            "If I could, I would ask a question.",
        ]
    )
    assert review_cues(d["turns"], []) == []


def test_one_suggestion_per_turn_with_a_strict_cap_and_no_overlap():
    d = make(["I 'll send you the monthly report tomorrow ." for _ in range(28)])
    cues = review_cues(d["turns"], [{"refs": ["t1", "t2"]}])
    assert len(cues) == 6 and not {"t1", "t2"}.intersection(i["ref"] for i in cues)
    assert len(set(c["ref"] for c in cues)) == 6


def test_no_review_cues_in_shared_draft_or_task_list(client):
    path = "/v1/studio"
    body = {
        "parts": [
            {
                "content": "Speaker 1: Well I 'll send you the revised report tomorrow .\nSpeaker 2: Okay."
            }
        ]
    }
    preview = client.post(path + "/imports/preview", json=body).json()
    event = client.post(
        path + "/imports",
        json={**body, "idempotency_key": "one", "preview_hash": preview["preview_hash"]},
    ).json()
    url = path + "/meetings/" + event["meeting_id"]
    d = client.get(url).json()
    assert d["minutes"]["review_cues"]
    result = client.post(
        url + "/export",
        json={"format": "markdown", "source_revision": d["source_revision"], "base_revision": 0},
    ).json()
    assert "待确认行动" not in result["content"] and "待复核的口头承诺" not in result["content"]
    assert not client.get("/v1/product/tasks").json()
