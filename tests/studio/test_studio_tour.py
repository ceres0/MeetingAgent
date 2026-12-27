"""The public exercise starts from an empty offline project without inheriting local settings."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from meeting_agent.studio.tour import METRICS, PROJECT, walkthrough

ROOT = "/v1/studio"


def test_daily_library_never_gains_demo_state(client):
    library = client.get(ROOT + "/library").json()
    assert "tour" not in library and library["meetings"] == []


def test_walkthrough_refuses_an_existing_directory_without_touching_it(tmp_path):
    marker = tmp_path / "business.db"
    marker.write_bytes(b"not an empty folder")
    with pytest.raises(ValueError, match="empty"):
        walkthrough(tmp_path)
    assert marker.read_bytes() == b"not an empty folder" and list(tmp_path.iterdir()) == [marker]


def test_walkthrough_ignores_local_settings_and_a_second_start_uses_different_ids(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("AGENT_DATA_DIR=private\nHARNESS_PROVIDER=invalid\n")
    monkeypatch.setenv("AGENT_DATA_DIR", str(tmp_path / "private"))
    monkeypatch.setenv("HARNESS_PROVIDER", "invalid")
    monkeypatch.setenv("AGENT_API_TOKENS", "invalid")
    outputs = []
    for name in ("one", "two"):
        stage = tmp_path / name
        stage.mkdir()
        app = walkthrough(stage, date(2026, 12, 27))
        with TestClient(app) as c:
            library = c.get(ROOT + "/library").json()
            assert not library["gateway"]["available"] and not library["speech"]
            assert len(library["meetings"]) == 15 and len(library["tasks"]) == 4
            assert {v["status"] for v in library["tasks"]} == {
                "completed",
                "blocked",
                "open",
                "in_progress",
            }
            info = library["tour"]
            assert info["corrected"] == 0 and info["preserved"] == 2
            assert library["projects"][0]["name"] == PROJECT
            assert library["projects"][0]["project_id"] == info["project_id"]
            assert (stage / "business.db").exists()
            outputs.append(info["project_id"])
            path = ROOT + "/meetings/" + info["latest"]
            doc = c.get(path).json()
            assert doc["followups"][0]["task_id"] == info["check_task"]
            assert doc["followups"][0]["suggested"] == "completed"
            assert doc["minutes"]["actions"][0]["due_date"] == "2026-12-28"
            payload = {
                "draft": info["draft"],
                "base_revision": doc["revision"],
                "source_revision": doc["source_revision"],
            }
            report = c.post(path + "/verify", json=payload).json()
            assert report["lines"][0]["suggestion"] == METRICS
            assert len(report["lines"][0]["quantity_issues"]) == 2
            brief = c.post(
                ROOT + "/brief",
                json={
                    "project_id": info["project_id"],
                    "topics": [info["topic"], info["issue"]],
                    "include_history": True,
                },
            ).json()
            assert brief["earlier_open"] == 1 and brief["scope"]["historical"] == [info["first"]]
            assert any(v["kind"] == "condition" for v in brief["topics"][0]["evidence"])
            assert [v["when"] for v in brief["topics"][1]["evidence"][:2]] == ["latest", "earliest"]
            if name == "one":
                row = library["tasks"][0]
                assert (
                    c.patch(
                        ROOT + "/meetings/" + info["latest"] + "/flags", json={"archived": True}
                    ).status_code
                    == 200
                )
                assert row["meeting_id"] in {v["meeting_id"] for v in library["meetings"]}
            else:
                assert not any(v["archived"] for v in library["meetings"])
    assert not (tmp_path / "private").exists() and outputs[0] != outputs[1]
