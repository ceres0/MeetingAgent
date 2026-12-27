"""Human review of non-binding follow-up clues. No automatic owner, deadline or task."""

import pytest

from meeting_agent.studio.minutes import local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.spoken_work import strongest
from meeting_agent.studio.transcript import document


def report(lines):
    m, p = normalize(Intake(parts=[{"content": v} for v in lines]))
    return local_minutes(document(m.model_dump(), p, []))


@pytest.mark.parametrize(
    "speech",
    [
        "林悦：由于时间安排，我们先听销售组说明。",
        "林悦：由於時間安排，就由我們先報告。",
        "林悦：這個是今天上午整理出來的問題。",
        "林悦：这是今天上午整理出来的几个问题。",
        "林悦：我今天看到的資訊是整理了一些表格出來。",
        "林悦：我今天至少會議要完成這件事情。",
        "林悦：請主任上台說明。",
        "林悦：上次會議後，已經向每位寄出文件。",
        "林悦：公司每週固定召開一次會議。",
        "林悦：我們會後再確認。",
        "林悦：我們會在會後通知客戶，這件事取消。",
        "林悦：我們原本會提供資料，但現在已經撤回。",
        "林悦：我負責的是校內活動的規劃業務。",
    ],
)
def test_history_discourse_and_cancellation_do_not_suggest_tasks(speech):
    notes = report([speech])
    assert (
        not notes["actions"] and not notes.get("followup_cues") and not notes.get("followup_extra")
    )


@pytest.mark.parametrize(
    "speech",
    [
        "林悦：林悦今天整理周报。",
        "林悦：我今天上午整理确认名单。",
        "林悦：我会在明天提交客户清单。",
    ],
)
def test_clear_existing_assignments_survive(speech):
    notes = report([speech])
    assert notes["actions"][0]["owner"] == "林悦"
    assert not notes.get("followup_cues") and not notes.get("followup_extra")


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("我們會在下週一把新版報名表寄給各位。", "followup"),
        ("請研發部會後提供測試報告。", "request"),
        ("我會在下週三寄出設計報告。", "personal"),
        ("如果工程通過，我們會在會後通知客戶。", "conditional"),
        ("我们会在会后把名单交给项目团队。", "followup"),
    ],
)
def test_rendered_turn_offsets_and_no_implicit_assignment(text, kind):
    mark = strongest(text)
    assert mark and mark[1]["kind"] == kind
    item = mark[1]
    assert text[item["start"] : item["end"]] == item["quote"] and "owner" not in item
    if kind == "conditional":
        assert "如果" in item["quote"]


def test_unicode_highlight_skips_the_finished_clause():
    s = "🌿 今天已經發出舊通知，後續我們會再提供更新資料。"
    item = report([s])["followup_cues"][0]
    assert s[item["start"] : item["end"]] == item["quote"] == "後續我們會再提供更新資料。"
    assert item["start"] == 12


def test_retraction_respects_source_and_subject():
    a = "小林：我們會後將提供測試報告。"
    b = "小林：這份報告不用再送了。"
    c = "小林：預算會取消，晚餐也不用訂了。"
    assert not report([a + "\n" + b]).get("followup_cues")
    assert report([a + "\n" + c])["followup_cues"][0]["ref"] == "t1"
    assert report([a, b])["followup_cues"][0]["ref"] == "t1"


def test_review_budget_is_separate_from_agreed_tasks():
    data = report(["\n".join(f"小林：我們會後將提供第{i}份測試報告。" for i in range(12))])
    top = data["followup_cues"]
    rest = data.get("followup_extra")
    assert len(top) == 4 and len(rest) == 2
    assert len({t["ref"] for t in [*top, *rest]}) == 6 and not data["actions"]


def test_defer_restore_receipts_and_correction(client):
    api = "/v1/studio"
    p = {"parts": [{"content": "林月：我們會後將提供測試報告。\n周扬：我在這裡說明情況。"}]}
    preview = client.post(api + "/imports/preview", json=p).json()
    receipt = (
        client.post(
            api + "/imports",
            json={**p, "idempotency_key": "follow", "preview_hash": preview["preview_hash"]},
        )
        .raise_for_status()
        .json()
    )
    link = api + "/meetings/" + receipt["meeting_id"]

    def read():
        return client.get(link).raise_for_status().json()

    d = read()
    assert d["minutes"]["followup_cues"][0]["ref"] == "t1"
    edit = {
        "kind": "cue_review",
        "value": "later",
        "target": "t1",
        "source_revision": d["source_revision"],
        "base_revision": 0,
        "idempotency_key": "later",
    }

    def post(**new):
        return client.post(link + "/corrections", json={**edit, **new})

    assert post(target="t2").status_code == 422 and post(value="restore").status_code == 422
    assert post().json() == post().json() == {"revision": 1}
    assert post(idempotency_key="duplicate-tab").status_code == 409
    after = read()
    assert after["deferred_cues"] == ["t1"] and after["content_revision"] == 0
    assert d["turns"] == after["turns"] and after["changes"][0]["value"] == "later"
    post(base_revision=1, value="restore", idempotency_key="restore").raise_for_status()
    assert not read()["deferred_cues"]
    post(base_revision=2, idempotency_key="again").raise_for_status()
    post(
        base_revision=3, kind="text", value="我們明天會提供驗收資料。", idempotency_key="new-text"
    ).raise_for_status()
    assert not read()["deferred_cues"] and read()["turns"][0]["quote"] == d["turns"][0]["quote"]
    assert not client.get("/v1/product/tasks").json()


def test_single_initial_is_not_a_preselected_name():
    m, p = normalize(
        Intake(
            parts=[
                {
                    "format": "speaker_md",
                    "content": "### A:\n我负责准备报名资料。\n### B:\n明天讨论。",
                }
            ]
        )
    )
    notes = local_minutes(document(m.model_dump(), p, []))
    assert all(item["owner"] is None for item in notes["actions"])
