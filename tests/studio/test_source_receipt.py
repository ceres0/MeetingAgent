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
