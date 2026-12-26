from meeting_agent.studio.constraints import absent, literal_requirements
from meeting_agent.studio.evidence import EvidenceIndex
from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document


def sample():
    text = "林方：服务端上线灰度范围扩大到了 25%。\n赵晨：上周的服务端试点调整与回访都已完成。"
    m, p = normalize(Intake(parts=[{"content": text}]))
    return document(m.model_dump(mode="json"), p, [])


def test_literals_respect_number_boundaries_case_and_quoted_terms():
    expected = literal_requirements("“退款规则”在 SDK v2.35 中调整到了 ５％，关联 BUG-409 吗？")
    assert expected == ["退款规则", "SDK", "v2.35", "5%", "BUG-409"]
    assert absent(expected, ["退款规则对应的 sdk 使用 v2.35，保持25%，关联 bug-4091。"]) == [
        "5%",
        "BUG-409",
    ]


def test_caution_keeps_the_original_lead_but_exposes_uncovered_terms():
    d = sample()
    s = local_minutes(d)
    q = "服务端上线灰度范围扩大到了 15% 还是 30%？"
    original = answer(d, q, s)
    assert original["items"]
    cautious = answer(d, q, s, strict=True)
    assert cautious["insufficient"] and cautious["intent"] == "evidence_gap"
    assert cautious["unmatched"] == ["15%", "30%"] and not cautious["items"]
    assert cautious["related"][0]["refs"] == original["items"][0]["refs"]
    assert not answer(d, "服务端上线灰度范围是不是 25%？", s, strict=True)["insufficient"]


def test_one_missing_literal_receives_warning_without_implicitly_agreeing():
    d = sample()
    result = answer(d, "服务端上线灰度范围扩大到 50% 了吗？", local_minutes(d), strict=True)
    assert result["cautious"] and result["unmatched"] == ["50%"]
    assert all("50%" not in row["text"] for row in result["items"])


def test_reweighting_never_displaces_a_direct_hit_in_the_first_five():
    turns = [
        {
            "speaker": "李刚",
            "text": f"谢谢您的提问。第{i}期订单发货和快递仓储成本有哪些变化，订单成本{'发货' * i}",
        }
        for i in range(8)
    ]
    index = EvidenceIndex(turns)
    q = "您好，想了解一下过去一季度各类订单发货和快递仓储成本有哪些变化，能否详细说明？"
    order = list(range(8))
    result = index._answer_order(q, order, [10, 9, 8, 7, 6, 5, 4, 3])
    assert sorted(result[:5]) == order[:5] and result[5:] == order[5:]


def test_cautious_qa_is_local_and_does_not_modify_a_meeting_or_task(client):
    url = "/v1/studio/meetings/sample"
    d = client.get(url).json()
    reply = client.post(
        url + "/ask",
        json={
            "source_revision": d["source_revision"],
            "base_revision": 0,
            "strict": True,
            "question": "用户灰度开放的比例是 70% 还是 80%？",
        },
    )
    assert reply.status_code == 200 and reply.json()["insufficient"]
    assert client.get(url).json() == d
    assert client.get("/v1/product/tasks").json() == []


def test_default_excerpt_warns_without_declining_the_original_question():
    d = sample()
    m = local_minutes(d)
    reply = answer(d, "服务端上线灰度范围是不是 25% 或 5%？", m)
    assert reply["items"] and reply["unseen_numbers"] == ["5%"]
    assert not reply.get("cautious") and not reply["unchecked_numbers"]
    assert "unseen_numbers" not in answer(d, "服务端上线灰度范围是不是 ２５％？", m)
    assert "unseen_numbers" not in answer(d, "服务端上线灰度范围是不是 5%？", m, strict=True)


def test_warning_is_limited_to_displayed_text_with_a_bounded_review_budget():
    from meeting_agent.studio.constraints import check_excerpt_numbers

    result = {"items": [{"text": "版本 1.32 已经上线，票据 FIX-235。", "refs": ["t1"]}]}
    updated = check_excerpt_numbers("FIX-23 是 1.3 或 1.32 吗，涉及 SDK 吗？", result)
    assert updated["unseen_numbers"] == ["FIX-23", "1.3"]
    assert (
        check_excerpt_numbers("共 " + " ".join(f"{n}%" for n in range(15)), result)[
            "unchecked_numbers"
        ]
        == 3
    )
    assert "unseen_numbers" not in result
    assert check_excerpt_numbers("FIX-23", {"items": []}) == {"items": []}
