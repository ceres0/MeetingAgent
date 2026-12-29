"""Recovery must be distinct from accepting, truncating or regenerating a reply."""

import pytest

from meeting_agent.studio.source_receipt import offered_refs
from tests.studio.test_intelligence import OTHER, ROOT, gateway, response, sample, wait

UNSAFE = "未采纳的整段生成文字"
IDS = [f"t{j}" for j in range(1, 10)]


def item(names):
    return {"items": [{"refs": names, "text": UNSAFE}]}


@pytest.mark.parametrize("n", [6, 7, 8])
def test_full_navigation_receipt_on_rejection_survives_reload_and_same_key(client, n):
    path, base = sample(client)
    used = []

    def model(request):
        used.append(1)
        return response(item(IDS[:n][::-1]))

    client.app.state.studio.gateway = gateway(model)
    request = {**base, "tool": "ask", "question": "核对本次说明。"}
    plan = client.post(path + "/assist/preview", json=request).json()
    args = {
        **request,
        "preview_hash": plan["preview_hash"],
        "allow_cloud": True,
        "request_key": "rejected",
    }
    assert not used
    job = wait(client, client.post(path + "/assist", json=args).json())
    assert job["status"] == "failed" and job["error"] == "review_extra_sources"
    assert job["review_refs"] == IDS[:n] and "result" not in job
    assert client.get(ROOT + "/jobs/" + job["job_id"], headers=OTHER).status_code == 404
    assert client.post(path + "/assist", json=args).json() == job
    current = client.get(path).json()
    assert current["recent_jobs"][0] == job and UNSAFE not in str(current)
    assert not client.get("/v1/product/tasks").json()
    with client.app.state.store._connection() as db:
        body = db.execute(
            "SELECT result FROM studio_jobs WHERE job_id=?", (job["job_id"],)
        ).fetchone()["result"]
        assert UNSAFE not in body and request["question"] not in body
    assert used == [1]


@pytest.mark.parametrize(
    "names",
    [
        IDS[:5],
        IDS,
        IDS[:5] + ["t1"],
        IDS[:5] + ["t10"],
        IDS[:5] + [True],
        IDS[:5] + [[]],
        IDS[:5] + ["bogus"],
    ],
)
def test_never_return_a_subset_or_unavailable_identifiers(names):
    assert not offered_refs(item(names), IDS)


def test_recovery_checks_shape_and_actual_disclosure():
    assert not offered_refs(item(IDS[:6]), IDS[1:])
    assert not offered_refs(item(IDS[:6]) | {"other": True}, IDS)
    for changes in ({"text": ""}, {"text": 5}, {"text": "长" * 801}, {"other": 1}, {"refs": False}):
        body = item(IDS[:6])
        body["items"][0].update(changes)
        assert not offered_refs(body, IDS)
    assert not offered_refs({"items": item(IDS[:6])["items"] * 2}, IDS)


@pytest.mark.parametrize(
    "refs", [["bad"], ["t0"], ["t1", "t1"], ["t11"], [True], [[]], [], IDS[:6]]
)
def test_also_validate_the_later_sources_when_the_first_number_was_wrong(refs):
    from meeting_agent.studio.source_receipt import value_sources

    rows = item(["t1"])["items"] + item(refs)["items"]
    assert not value_sources({"items": rows}, IDS)
    assert not value_sources(item(["t1"]), IDS[1:])
    assert not value_sources({"items": [{"refs": ["t1"], "text": "正文引用 t2"}]}, IDS)


def test_numeric_rejection_only_returns_source_ids_in_transcript_order(client):
    path, base = sample(client)
    requests = []

    def model(request):
        requests.append(1)
        return response(
            {
                "items": [
                    {"text": UNSAFE + "755353元", "refs": ["t4", "t2"]},
                    {"text": "第二句也不应保留", "refs": ["t1", "t2"]},
                ]
            }
        )

    client.app.state.studio.gateway = gateway(model)
    req = {**base, "tool": "ask", "question": "请读一下这里的结算数字。"}
    plan = client.post(path + "/assist/preview", json=req).json()
    args = {
        **req,
        "preview_hash": plan["preview_hash"],
        "allow_cloud": True,
        "request_key": "numeric-failure",
    }
    job = wait(client, client.post(path + "/assist", json=args).json())
    assert job["status"] == "failed" and job["error"] == "unverified_number"
    assert "result" not in job and job["review_refs"] == ["t1", "t2", "t4"]
    assert client.get(ROOT + "/jobs/" + job["job_id"], headers=OTHER).status_code == 404
    assert client.post(path + "/assist", json=args).json() == job
    assert client.get(path).json()["recent_jobs"][0] == job
    assert requests == [1]
    with client.app.state.store._connection() as db:
        body = db.execute(
            "select result from studio_jobs where job_id=?", (job["job_id"],)
        ).fetchone()["result"]
    import json

    assert json.loads(body) == {"review_refs": job["review_refs"]}
    assert not client.get("/v1/product/tasks").json()
