"""An annual file is a proposal. Users choose the lines, dates, scope and destination."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from meeting_agent.studio import series_import
from meeting_agent.studio.series import sections
from meeting_agent.studio.sources import SourceError

ROOT = "/v1/studio"
API = ROOT + "/collections"
INPUT = {
    "name": "周会记录.md",
    "content": (
        "# 项目年度会议纪要\r\n\r\n"
        "## 2025-04-02 研发例会\r\n"
        "我来补齐流程图。\r\n"
        "2025-04-05 之前完成测试。\r\n"
        "## 2025-04-09 研发例会\r\n"
        "因节假日冲突，本次会议顺延。\r\n"
        "## 2025-04-16 研发例会\r\n"
        "会议决定先试点。\r\n"
    ),
}
OTHER = {"X-API-Key": "test-workspace-beta-key"}


def payload(client, project=None):
    plan = client.post(API + "/inspect", json=INPUT).json()
    assert [(m["first"], m["last"]) for m in plan["sessions"]] == [(1, 5), (6, 7), (8, 9)]
    assert plan["sessions"][1]["flags"] == ["notice"]
    return {
        **INPUT,
        "project_id": project,
        "meeting_timezone": "Asia/Shanghai",
        "picks": [
            {k: r[k] for k in ("first", "title", "meeting_date")}
            for r in plan["sessions"]
            if not r["flags"]
        ],
    }


def stage(client, data):
    result = client.post(API + "/preview", json=data).json()
    return {**data, "preview_hash": result["preview_hash"], "idempotency_key": "archive"}


def library(client):
    return client.get(ROOT + "/library").json()["meetings"]


def test_batch_is_scoped_ordered_repeatable_and_does_not_create_tasks(client):
    project = client.post("/v1/product/projects", json={"name": "汇编"}).json()["project_id"]
    data = payload(client, project)
    packet = stage(client, data)
    assert not library(client)
    assert client.post(API, json=packet, headers=OTHER).status_code == 404
    answer = client.post(API, json=packet).json()
    assert not answer["replayed"] and len(answer["meetings"]) == 2
    again = client.post(API, json=packet).json()
    assert again["replayed"] and again["meetings"] == answer["meetings"]
    duplicate = client.post(API, json={**packet, "idempotency_key": "retry-as-new"}).json()
    assert not any(m["created"] for m in duplicate["meetings"])
    assert len(library(client)) == 2
    assert not client.get("/v1/product/tasks").json()
    first, last = [
        client.get(ROOT + "/meetings/" + r["meeting_id"]).json() for r in answer["meetings"]
    ]
    assert first["meeting_date"] == "2025-04-02" and last["meeting_date"] == "2025-04-16"
    assert first["project_id"] == last["project_id"] == project
    assert first["parts"][0]["name"].endswith("第 1–5 行")
    assert first["turns"][0]["quote"] == "# 项目年度会议纪要"
    assert all("顺延" not in r["quote"] for r in first["turns"] + last["turns"])
    assert "流程图" not in str(last)
    assert not client.get(ROOT + "/library", headers=OTHER).json()["meetings"]


def test_mid_batch_failure_rolls_back_meetings_project_links_and_receipts(client, monkeypatch):
    project = client.post("/v1/product/projects", json={"name": "回滚"}).json()["project_id"]
    packet = stage(client, payload(client, project))
    original = series_import.ingest
    called = []

    def fail_after_one(store, scope, item):
        if isinstance(item, series_import.ImportRequest):
            called.append(item)
            if len(called) == 2:
                raise SourceError("invalid_text")
        return original(store, scope, item)

    monkeypatch.setattr(series_import, "ingest", fail_after_one)
    assert client.post(API, json=packet).status_code == 422
    assert len(called) == 2 and not library(client)
    with client.app.state.store._connection() as db:
        for table in (
            "studio_collection_receipts",
            "studio_receipts",
            "studio_sources",
            "meeting_projects",
            "meetings",
        ):
            assert db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] == 0
    monkeypatch.setattr(series_import, "ingest", original)
    assert all(m["created"] for m in client.post(API, json=packet).json()["meetings"])


def test_concurrent_retry_returns_a_single_receipt(client):
    packet = stage(client, payload(client))
    barrier = Barrier(2)

    def write():
        barrier.wait(timeout=10)
        return client.post(API, json=packet).json()

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(write) for _ in range(2)]
        one, two = [f.result() for f in futures]
    assert one["replayed"] != two["replayed"] and one["meetings"] == two["meetings"]
    assert len(library(client)) == 2
    assert client.post(API, json={**packet, "picks": packet["picks"][:1]}).status_code == 409


def test_freeze_text_and_dates_and_scope_on_confirmation(client):
    packet = stage(client, payload(client))
    for changes in [
        {"picks": packet["picks"][:1]},
        {"picks": [{**r, "meeting_date": "2028-01-01"} for r in packet["picks"]]},
        {"name": "另一份纪要.txt"},
        {"cuts": [6, 8]},
        {"content": packet["content"].replace("顺延", "稍后")},  # unselected text also binds
    ]:
        assert client.post(API, json={**packet, **changes}).status_code == 409
    assert client.post(API, json=packet, headers=OTHER).status_code == 409
    assert not library(client)


@pytest.mark.parametrize("cuts", [[1], [2, 2], [5, 4], [15], [-1], [1.5], [True], [2, 3]])
def test_invalid_or_empty_manual_ranges_are_not_swallowed(client, cuts):
    assert client.post(API + "/inspect", json={**INPUT, "cuts": cuts}).status_code == 422


def test_manual_adjustment_is_lossless_and_selection_must_follow_source(client):
    text = "原首行。\r\n  \r\n二期讨论。\n尾行。"
    packet = {"name": "历史.txt", "content": text, "cuts": [3]}
    items = client.post(API + "/inspect", json=packet).json()["sessions"]
    assert [i["first"] for i in items] == [1, 3]
    picks = [{k: r[k] for k in ("first", "title", "meeting_date")} for r in items]
    for invalid in ([], picks[::-1], picks + picks[:1], [{**picks[0], "first": 2}]):
        assert client.post(API + "/preview", json={**packet, "picks": invalid}).status_code == 422
    selection = series_import.Selection(**packet, picks=picks)
    assert "".join(row.parts[0].content for _, _, row in series_import.selected(selection)) == text


def test_heading_dates_malformed_values_and_deadlines():
    data = sections("2026-01--07 周会\n2026-01-08 前完成\n2026-02-30 月会\n3月5日周会\n结束")
    assert [m["meeting_date"] for m in data["sessions"]] == ["2026-01-07", None, None]
    assert all("verify_date" in m["flags"] for m in data["sessions"])
    data = sections("## 2026-01-07 例会\n2026-01-12 之前验收。\n2026-01-15 已经延期。\n1.2.3")
    assert len(data["sessions"]) == 1


def test_same_date_warns_without_dropping_content_or_merging_unrelated_topics():
    repeats = "本期先处理模块接入，另行核对迁移方案和测试数据。" * 5
    data = sections(
        f"# 2026-01-07 研发例会\n{repeats}\n# 2026-01-07 业务例会\n不同内容。\n# 2026-01-07 研发例会\n{repeats}"
    )
    first, second, third = data["sessions"]
    assert "same_day" in second["flags"] and third["repeat_of"] == first["first"]
    assert "possible_duplicate" in third["flags"]


def test_excessive_boundaries_do_not_silently_truncate_content():
    text = "# 2025-02-06 评审会议\n正文\n" * 130
    data = sections(text)
    assert data["limited"] and data["sessions"][0]["last"] == 260
    with pytest.raises(SourceError, match="collection_size"):
        sections("正文\n" * 40001)
