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


def test_walkthrough_exposes_a_local_example_without_running_the_model_on_load(tmp_path):
    class Model:
        calls = 0

        def complete(self, text):
            self.calls += 1
            assert "指引牌" in text and "取件码" in text
            return '{"items":[{"text":"如果仍有顾客找不到取件码，门店才考虑增加指引牌，还没有决定。","refs":["t1"]}]}'

    m = Model()
    with TestClient(walkthrough(tmp_path, rewriter=m)) as c:
        data = c.get(ROOT + "/library").json()
        assert not data["gateway"]["available"] and not data["planner_available"]
        assert data["rewrite_limit"] == 600 and m.calls == 0
        tour = data["tour"]
        url = ROOT + "/meetings/" + tour["latest"]
        d = c.get(url).json()
        payload = {
            "source_revision": d["source_revision"],
            "base_revision": d["revision"],
            "ref": tour["rewrite_ref"],
        }
        assert not m.calls
        result = c.post(url + "/rewrite", json=payload).json()
        assert m.calls == 1 and result["state"] == "draft"
        assert result["items"][0]["refs"] == [tour["rewrite_ref"]]
        assert c.get(ROOT + "/library").json()["tasks"] == data["tasks"]


def test_tour_cli_reuses_verified_planner_only_when_explicit(monkeypatch, tmp_path):
    from typer.testing import CliRunner

    from meeting_agent.cli import app
    from meeting_agent.studio import local_planner

    class Loaded:
        def __init__(self, root):
            self.model = object()
            self.tokenizer = object()
            self.lock = object()
            assert root == tmp_path

    observed = []

    def serve(demo, **options):
        assert options["host"] == "127.0.0.1"
        with TestClient(demo) as c:
            data = c.get(ROOT + "/library").json()
            assert not data["gateway"]["available"]
            if data["rewrite_limit"]:
                assert demo.state.rewriter.lock is demo.state.planner.lock
            observed.append(bool(data["rewrite_limit"]))

    monkeypatch.setattr(local_planner, "LocalPlanner", Loaded)
    monkeypatch.setattr("uvicorn.run", serve)
    for args in ([], ["--rewrite-dir", str(tmp_path)]):
        result = CliRunner().invoke(app, ["studio-tour", "--planner-dir", str(tmp_path), *args])
        assert result.exit_code == 0, result.output
    assert observed == [False, True]
