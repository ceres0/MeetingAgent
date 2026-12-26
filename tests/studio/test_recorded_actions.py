"""Only human selections create local tasks. Imported filing notices are evidence."""

from datetime import date

import pytest

from meeting_agent.studio.minutes import local_minutes
from meeting_agent.studio.sources import Intake, SourceError, normalize
from meeting_agent.studio.transcript import document

NOTE = "Action: megan: send the updated minutes"
CREATED = "Created ACTION-871 - Send the updated minutes [on Megan Chen - due 2026-09-12]."
HTML = f"""<!doctype html><html>
<head><title>Not a meeting field</title></head>
<header><h1>Design sync</h1><h2>05 September 2026</h2></header>
<nav>Links</nav>
<main id=meeting class=meeting>
 <h3>Launch calendar</h3>
 <p class=phone><cite>Rae:</cite> Plan the launch review.</p>
 <p class=action><strong>Action:</strong> megan: send the updated minutes</p>
 <p class=bot><cite>&lt;trackbot&gt;</cite> {CREATED}</p>
 <p class=bot><cite>&lt;trackbot&gt;</cite> Closed action-871.</p>
 <p class=bot><cite>&lt;trackbot&gt;</cite> Re-opened action-871.</p>
 <p class=resolution><strong>Resolution:</strong> Ship in stages.</p>
 <p class=phone hidden>Action: pat: silent tag</p>
 <script>Action: kim: fake registration</script>
 <p class=phone><a href="https://example.test/omitted">visible link</a></p>
</main>
<div id=ActionSummary><p class=action>{NOTE}</p></div>
</html>"""


def packet(text=HTML):
    return {"parts": [{"format": "html", "name": "minutes.html", "content": text}]}


def parse(*texts):
    items = [{"format": "text", "content": t} for t in texts]
    m, parts = normalize(Intake(parts=items))
    doc = document(m.model_dump(mode="json"), parts, [])
    return local_minutes(doc)


def test_static_html_preserves_only_visible_paragraphs_and_citations():
    m, p = normalize(Intake(**packet()))
    assert m.title == "Design sync" and m.meeting_date == date(2026, 9, 5)
    assert m.transcript.count(NOTE) == 1 and "visible link" in m.transcript
    assert not any(
        x in m.transcript
        for x in ["fake registration", "silent tag", "example.test", "Not a meeting field"]
    )
    assert m.segments[0].topic == "Launch calendar"
    assert m.segments[0].speaker == "Rae"
    assert all(
        m.transcript[t.char_start : t.char_end] == row
        for t, row in zip(m.segments, m.transcript.splitlines(), strict=True)
    )
    doc = document(m.model_dump(mode="json"), p, [])
    result = local_minutes(doc)
    assert len(result["actions"]) == 1
    a = result["actions"][0]
    assert a["owner"] == "megan" and a["due_date"] is None and a["refs"] == ["t2"]
    assert a["source_record"] == {
        "id": "ACTION-871",
        "assignee": "Megan Chen",
        "due": "2026-09-12",
        "state": "reopened",
        "refs": ["t3", "t5"],
    }
    assert not {"t3", "t4", "t5"} & {ref for x in result["summary"] for ref in x["refs"]}


@pytest.mark.parametrize(
    "markup,expected",
    [
        ("<html><p class=action>Action: test</p></html>", "invalid_html"),
        ("<main id=meeting><section></section></main>", "no_speech"),
        ("<main id=meeting><p class=phone>Text", "invalid_html"),
        ("<main id=meeting></main><main id=meeting></main>", "invalid_html"),
    ],
)
def test_rejects_unknown_empty_and_multiple_html(markup, expected):
    with pytest.raises(SourceError, match=expected):
        normalize(Intake(**packet(markup)))


def test_scribe_legacy_angle_notation_recovers_failed_retries_once():
    lines = []
    for j, name in enumerate(["MeganChen", "MeganChen", "megan"], 1):
        lines.append(
            f"""<p class="irc">&lt;<cite>scribe</cite>&gt; ACTION: {name} to send the updated minutes [recorded in https://example.test/notes#action0{j}]</p>"""
        )
        response = "Error finding 'MeganChen'." if j < 3 else CREATED
        lines.append(f"""<p class="irc">&lt;<cite>trackbot</cite>&gt; {response}</p>""")
    text = '<div class="meeting">' + "".join(lines) + "</div>"
    m, p = normalize(Intake(**packet(text)))
    doc = document(m.model_dump(mode="json"), p, [])
    result = local_minutes(doc)
    assert len(result["actions"]) == 1
    action = result["actions"][0]
    assert action["text"] == "send the updated minutes" and action["refs"] == ["t5"]
    assert action["source_record"]["retry_refs"] == ["t1", "t2", "t3", "t4"]
    assert "recorded in" in doc["turns"][0]["quote"]


def test_bare_commands_still_need_an_owner_and_multi_person_fields_stay_unassigned():
    for text in (
        "#action send the report",
        "Action: ask Paul to submit the note",
        "Action: Megan and Rae to review findings",
        "Action: Team: send a report",
        "Action: need to send the report",
    ):
        assert parse(text)["actions"][0]["owner"] is None
    assert parse("Action: Megan to send the report")["actions"][0]["owner"] == "Megan"
    assert parse("Action: tom: update the brief")["actions"][0]["owner"] == "tom"
    assert not parse("Tom to send the revised report")["actions"]


def test_nearby_trackbot_failure_is_not_a_successful_or_historical_filing():
    error = parse(NOTE + "\ntrackbot: Error creating an ACTION: unavailable.")["actions"][0]
    assert error["source_record"] == {"state": "error", "refs": ["t2"]}
    assert not parse(
        "trackbot: action-871: Megan Chen to send the updated minutes -- due 2026-09-12 -- OPEN\ntrackbot: Closed action-871."
    )["actions"]


@pytest.mark.parametrize(
    "texts",
    [
        (NOTE + "\nRae: " + CREATED,),
        (NOTE + "\ntrackbot: " + CREATED.replace("minutes", "dates"),),
        (NOTE + "\ntrackbot: " + CREATED.replace("09-12", "02-31"),),
        (NOTE, "trackbot: " + CREATED),
        (NOTE + "\nAction: kate: draft a memo\ntrackbot: " + CREATED,),
        (NOTE + "\n" + "Pat: New topic.\n" * 6 + "trackbot: " + CREATED,),
        ("10:00:00 <Rae> " + NOTE + "\n10:05:00 <trackbot> " + CREATED,),
    ],
)
def test_no_link_from_unrelated_late_or_invalid_record(texts):
    assert not any(a.get("source_record") for a in parse(*texts)["actions"])


def test_failed_task_is_not_hidden_when_same_title_has_another_owner():
    result = parse(
        "Action: Rae to send the updated minutes\ntrackbot: Error finding 'Rae'.\n"
        + NOTE
        + "\ntrackbot: "
        + CREATED
    )
    assert [a["source_record"]["state"] for a in result["actions"]] == ["error", "created"]


def test_registry_status_does_not_write_reopen_or_close_any_task(client):
    root = "/v1/studio"
    data = packet()
    preview = client.post(root + "/imports/preview", json=data).json()
    item = client.post(
        root + "/imports",
        json={**data, "idempotency_key": "filing", "preview_hash": preview["preview_hash"]},
    ).json()
    url = root + "/meetings/" + item["meeting_id"]
    doc = client.get(url).json()
    assert not client.get("/v1/product/tasks").json()
    a = doc["minutes"]["actions"][0]
    request = {
        "source_revision": doc["source_revision"],
        "base_revision": doc["revision"],
        "items": [{"title": a["text"], "owner": a["owner"], "refs": a["refs"]}],
    }
    plan = client.post(url + "/tasks/preview", json=request).json()
    assert plan["items"][0]["source_record"]["id"] == "ACTION-871"
    assert plan["items"][0]["due_date"] is None and not client.get("/v1/product/tasks").json()
    approved = {**request, "decision": "approve", "preview_hash": plan["preview_hash"]}
    for _ in range(2):
        assert client.post(url + "/tasks", json=approved).status_code == 200
    tasks = client.get("/v1/product/tasks").json()
    assert len(tasks) == 1 and not tasks[0]["due_date"] and tasks[0]["status"] == "open"


def test_by_does_not_necessarily_mean_a_deadline():
    assert (
        parse("Chair: We will make our decisions meeting by meeting as we learn more.")["actions"]
        == []
    )
    assert (
        parse("Nora: I will send the agenda by email.")["actions"][0]["text"]
        == "send the agenda by email"
    )
    assert (
        parse("Nora: I will send the agenda by Friday.")["actions"][0]["text"] == "send the agenda"
    )


def test_person_only_seen_in_an_imported_receipt_is_masked_in_preview_and_copy(client):
    from meeting_agent.studio.masking import DisclosureMask

    m, p = normalize(Intake(**packet()))
    doc = document(m.model_dump(mode="json"), p, [])
    mask = DisclosureMask(doc["turns"], "", "", [])
    copied = " ".join(t["text"] for t in mask.rows(doc["turns"]))
    assert "megan" not in copied.lower() and "chen" not in copied.lower()
    assert "Megan Chen" not in mask.reverse.values()
    assert "Megan Chen" in doc["turns"][2]["text"]


def test_transfer_cues_are_bounded_and_do_not_create_tasks():
    r = parse(
        "Owner: Jamie to review the draft.\nBob: Send it by email.\nMira: upload the design notes."
    )
    assert not r["actions"]
    assert {v["ref"] for v in r.get("request_cues", [])} == {"t1", "t3"}
    assert all(set(v) == {"ref", "kind"} for v in r["request_cues"])
    many = parse("\n".join("Mira: update the floor plan" for i in range(10)))
    assert len(many["request_cues"]) + len(many["review_cues"]) <= 6
