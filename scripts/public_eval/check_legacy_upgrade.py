"""Rehearse an upgrade offline with two trusted source exports and synthetic SQLite data.

See docs/studio/upgrade-check.md for the inputs, interpretation and rollback boundaries.
"""

import argparse
import hashlib
import importlib.metadata
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

MEETING = {
    "title": "合成兼容性演练",
    "meeting_date": "2026-09-10",
    "transcript": "[10:00] 主持人：行动：补充检索用例；负责人：甲组；截止：9月13日。",
}
CASES = ("waiting", "approved", "completed", "failed_draft", "task_gap", "rejected")
DB_NAMES = ("business.db", "checkpoints.db")
STAGES = {
    "seed": ("main", "original"),
    "inspect": ("candidate", "upgrade"),
    "recover": ("candidate", "upgrade"),
    "reopen": ("candidate", "post"),
    "rollback": ("main", "restore"),
    "legacy_tests": ("candidate", "main"),
}


def export(source, target, tests=False):
    """Copy only application code, packaged web assets and the required contracts."""
    package = source / "src/meeting_agent"
    if package.resolve(strict=True) != package:
        raise ValueError("Source package must be a directory without symlinks")
    files = [source / "docs/openapi.json"]
    if tests:
        files.extend([source / "tests/test_api.py", source / "tests/test_workflow.py"])
    for path in sorted(package.rglob("*")):
        parts = path.relative_to(package).parts
        if any(part.startswith(".") or part == "__pycache__" for part in parts):
            continue
        if path.suffix == ".py" or (
            parts[0] == "web" and path.suffix in {".js", ".css", ".html", ".svg"}
        ):
            files.append(path)
    digest = hashlib.sha256()
    for path in files:
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError("Source files must be regular files without symlinks")
        relative = path.relative_to(source)
        dest = target / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = path.read_bytes()
        dest.write_bytes(data)
        digest.update(relative.as_posix().encode() + b"\x00")
        digest.update(hashlib.sha256(data).digest())
    if not (target / "src/meeting_agent/__init__.py").is_file():
        raise ValueError("Missing application package")
    return digest.hexdigest()


def backup(source, target):
    """Only called once the process owning the database pair has exited."""
    target.mkdir()
    for name in DB_NAMES:
        with closing(sqlite3.connect((source / name).as_uri() + "?mode=ro", uri=True)) as src:
            with closing(sqlite3.connect(target / name)) as dst:
                src.backup(dst)
                assert dst.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


def request(client, method, path, status=200, **kwargs):
    response = client.request(method, path, **kwargs)
    assert response.status_code == status, (method, path, response.status_code, status)
    return response.json()


def approval(run):
    return {"proposal_hash": run["result"]["proposal_hash"], "decision": "approve"}


def events(client, path):
    response = client.get(path + "/events")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    ids = [int(line[4:]) for line in response.text.splitlines() if line.startswith("id: ")]
    assert ids and ids == sorted(set(ids))
    after = client.get(path + "/events", headers={"Last-Event-ID": str(ids[-1])})
    assert after.status_code == 200 and not after.text
    return {"ids": ids, "sha256": hashlib.sha256(response.content).hexdigest()}


def tasks(client):
    rows = request(client, "GET", "/v1/tasks")
    assert len({row["task_id"] for row in rows}) == len(rows)
    assert len({row["run_id"] for row in rows}) == len(rows)
    return {row["run_id"]: row["task_id"] for row in rows}


def seed(app, client, model):
    meeting = request(client, "POST", "/v1/meetings", 201, json=MEETING)
    store = app.state.store
    runs = {}
    for case in CASES:
        model.fail = case == "failed_draft"
        body = {
            "meeting_id": meeting["meeting_id"],
            "question": "确认行动负责人截止时间",
            "mode": "actions",
            "idempotency_key": case,
        }
        run = request(client, "POST", "/v1/runs", json=body)
        rid = run["run_id"]
        path = f"/v1/runs/{rid}"
        assert run["status"] == ("failed" if model.fail else "awaiting_approval"), case
        if case == "approved":
            # The business decision committed, but the interrupted graph has not resumed.
            store.decide_proposal("local", rid, run["result"]["proposal_hash"], "approve")
        if case in ("completed", "rejected"):
            choice = "reject" if case == "rejected" else "approve"
            run = request(
                client, "POST", path + "/approval", json=approval(run) | {"decision": choice}
            )
            assert run["status"] == case
        if case == "task_gap":
            execute = store.execute_proposal

            def after_commit(*args, original=execute, **kwargs):
                original(*args, **kwargs)
                raise RuntimeError("Simulated interruption after the task commit")

            with patch.object(store, "execute_proposal", after_commit):
                run = request(client, "POST", path + "/approval", json=approval(run))
                assert run["status"] == "failed"
        runs[case] = {
            "run": run,
            "body": body,
            "events": events(client, path),
            "proposal": store.get_proposal("local", rid),
        }
    before = tasks(client)
    assert set(before) == {runs[key]["run"]["run_id"] for key in ("completed", "task_gap")}
    return {"runs": runs, "tasks": before, "meeting": meeting}


def verify(app, client, model, data, mode):
    before = data["tasks"]
    meeting = data["meeting"]
    mid = meeting["meeting_id"]
    assert len(request(client, "GET", "/v1/meetings")) == 1
    detail = request(client, "GET", f"/v1/meetings/{mid}")
    assert all(detail[key] == value for key, value in MEETING.items())
    chunks = request(client, "GET", f"/v1/meetings/{mid}/chunks")
    assert chunks[0]["text"] == MEETING["transcript"]
    # Check routing without touching a vector service.
    request(client, "POST", "/v1/meetings/absent/index", 404)
    assert tasks(client) == before
    for case, item in data["runs"].items():
        old, payload = item["run"], item["body"]
        rid = old["run_id"]
        path = "/v1/runs/" + rid
        info = request(client, "GET", path)
        assert info["status"] == old["status"], (case, info["status"])
        proposal = app.state.store.get_proposal("local", rid)
        assert proposal == item["proposal"], case
        assert events(client, path) == item["events"], case
        assert request(client, "POST", "/v1/runs", json=payload)["run_id"] == rid
        request(client, "POST", "/v1/runs", 409, json=payload | {"question": "不同问题"})
        if mode == "inspect":
            continue
        if case == "waiting":
            assert request(client, "POST", path + "/retry")["status"] == "awaiting_approval"
            request(
                client,
                "POST",
                path + "/approval",
                409,
                json=approval(old) | {"proposal_hash": "0" * 64},
            )
            assert rid not in tasks(client)
        if case == "failed_draft":
            info = request(client, "POST", path + "/retry")
            assert info["status"] == "awaiting_approval"
            assert rid not in tasks(client)
        if case in ("approved", "completed", "task_gap", "rejected"):
            info = request(client, "POST", path + "/retry")
            assert info["status"] == ("rejected" if case == "rejected" else "completed"), case
        decision = approval(info)
        if case == "rejected":
            decision["decision"] = "reject"
        if item["proposal"]:
            assert decision["proposal_hash"] == item["proposal"]["proposal_hash"]
        expected = "rejected" if case == "rejected" else "completed"
        for _ in range(2):
            current = request(client, "POST", path + "/approval", json=decision)
            assert current["run_id"] == rid and current["status"] == expected
        other = "approve" if case == "rejected" else "reject"
        request(client, "POST", path + "/approval", 409, json=decision | {"decision": other})
    after = tasks(client)
    assert before.items() <= after.items()
    if mode == "inspect":
        assert after == before and not model.calls
    else:
        assert set(after) == {
            v["run"]["run_id"] for k, v in data["runs"].items() if k != "rejected"
        }
        assert model.calls == ["draft"], model.calls
    return after


def offline_guard(event, args):
    if event in {"socket.connect", "socket.bind", "socket.getaddrinfo", "socket.sendto"}:
        raise RuntimeError("External sockets disabled for this rehearsal")


def cli_check(studio):
    from fastapi.testclient import TestClient
    from typer.testing import CliRunner

    from meeting_agent.cli import app

    def probe(api, **kwargs):
        with TestClient(api) as client:
            assert request(client, "GET", "/health")["status"] == "ok"
            if studio:
                assert client.get("/").status_code == 200

    with patch("uvicorn.run", side_effect=probe) as run:
        args = ["studio", "--offline"] if studio else ["serve", "--fake"]
        result = CliRunner().invoke(app, args)
        if result.exception:
            raise result.exception
        assert run.call_count == 1 and result.exit_code == 0


def capture(app, client, old):
    runs = {}
    for case, item in old["runs"].items():
        rid = item["run"]["run_id"]
        path = f"/v1/runs/{rid}"
        runs[case] = {
            "body": item["body"],
            "run": request(client, "GET", path),
            "proposal": app.state.store.get_proposal("local", rid),
            "events": events(client, path),
        }
    return {"meeting": old["meeting"], "runs": runs, "tasks": tasks(client)}


def child(tree, mode, directory):
    sys.addaudithook(offline_guard)
    sys.path.insert(0, str(tree / "src"))
    from fastapi.testclient import TestClient

    import meeting_agent.api as api
    from meeting_agent.config import Settings
    from meeting_agent.provider import FakeModel

    assert Path(api.__file__).resolve().is_relative_to(tree / "src")

    class Probe(FakeModel):
        def __init__(self):
            self.calls = []
            self.fail = False

        def complete(self, stage, payload):
            self.calls.append(stage)
            if self.fail and stage == "draft":
                raise RuntimeError("Simulated draft interruption")
            return super().complete(stage, payload)

    is_candidate = mode not in {"seed", "rollback"}
    model = Probe()
    settings = Settings(_env_file=None, provider="fake", retrieval_mode="bm25", data_dir=directory)
    app = api.create_app(settings, model, **({"offline": True} if is_candidate else {}))
    expected_api = json.loads((tree / "docs/openapi.json").read_text())
    assert app.openapi()["paths"] == expected_api["paths"]
    assert app.openapi()["components"]["schemas"] == expected_api["components"]["schemas"]
    state = Path("state.json")
    final = Path("final.json")
    with TestClient(app) as client:
        health = request(client, "GET", "/health")
        assert health["status"] == "ok"
        # Record policy changes separately from the old, same-origin client contract.
        host_status = client.get("/health", headers={"Host": "other.invalid"}).status_code
        origin_status = client.post(
            "/v1/runs", headers={"Origin": "https://other.invalid"}, json={}
        ).status_code
        if mode == "seed":
            snapshot = seed(app, client, model)
            state.write_text(json.dumps(snapshot))
        elif mode == "reopen":
            snapshot = json.loads(final.read_text())
            verify(app, client, model, snapshot, "inspect")
            for case, item in snapshot["runs"].items():
                rid = item["run"]["run_id"]
                decision = approval(item["run"])
                if case == "rejected":
                    decision["decision"] = "reject"
                result = request(client, "POST", f"/v1/runs/{rid}/approval", json=decision)
                assert result["status"] == item["run"]["status"]
            assert not model.calls and tasks(client) == snapshot["tasks"]
        else:
            snapshot = json.loads(state.read_text())
            verify(app, client, model, snapshot, mode)
            if mode == "recover":
                snapshot = capture(app, client, snapshot)
                final.write_text(json.dumps(snapshot))
        task_count = len(tasks(client))
    result = {
        "stage": mode,
        "version": health["version"],
        "tasks": task_count,
        "model_calls": model.calls,
        "documented_paths_match": True,
        "nonlocal_host_status": host_status,
        "cross_origin_invalid_body_status": origin_status,
        "status": "passed",
    }
    if mode in {"seed", "inspect"}:
        result["default_provider"] = Settings(_env_file=None).provider
        cli_check(False)
        result["serve_fake"] = "passed"
        if is_candidate:
            cli_check(True)
            result["studio_offline"] = "passed"
    print(json.dumps(result))


def compare(previous, current):
    old, new = [
        json.loads((tree / "docs/openapi.json").read_text()) for tree in (previous, current)
    ]
    for path, methods in old["paths"].items():
        for key, op in methods.items():
            assert op == new["paths"][path][key], (path, key)
    for key, schema in old["components"]["schemas"].items():
        updated = new["components"]["schemas"][key]
        assert set(updated.get("required", ())) <= set(schema.get("required", ()))
        for name, prop in schema.get("properties", {}).items():
            assert prop == updated["properties"][name], (key, name)
    return {
        "old_operations": sum(map(len, old["paths"].values())),
        "new_operations": sum(map(len, new["paths"].values())),
        "old_operations_and_existing_fields_preserved": True,
    }


def old_tests(candidate, main):
    import xml.etree.ElementTree as element_tree

    sys.addaudithook(offline_guard)
    sys.path.insert(0, str(candidate / "src"))
    import pytest

    import meeting_agent

    assert Path(meeting_agent.__file__).resolve().is_relative_to(candidate / "src")
    status = pytest.main(
        [
            "-q",
            "-p",
            "no:cacheprovider",
            "-c",
            "pytest.ini",
            "-o",
            "pythonpath=",
            "--junitxml=legacy-suite.xml",
            str(main / "tests/test_api.py"),
            str(main / "tests/test_workflow.py"),
        ]
    )
    if status:
        raise SystemExit(status)
    suite = element_tree.parse("legacy-suite.xml").find("testsuite")
    assert suite is not None and int(suite.attrib["skipped"]) == 0
    print(
        json.dumps(
            {"stage": "legacy_tests", "status": "passed", "tests": int(suite.attrib["tests"])}
        )
    )


def worker(mode):
    # The parent copies this script beside both exports. Workers take no database path.
    root = Path.cwd()
    assert Path(__file__).resolve() == root / "upgrade_worker.py"
    tree, target = STAGES[mode]
    if mode == "legacy_tests":
        (root / "pytest.ini").write_text("[pytest]\n")
        old_tests(root / tree, root / target)
    else:
        child(root / tree, mode, root / target)


def invoke(root, mode):
    result = subprocess.run(
        [sys.executable, "-I", "-B", "upgrade_worker.py", "_worker", mode],
        cwd=root,
        env={
            "PATH": "/usr/bin:/bin",
            "HOME": str(root),
            "TMPDIR": str(root),
            "AGENT_DATA_DIR": str(root / "cli"),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        },
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if result.returncode:
        # Keep local paths and captured test payloads out of the public report.
        raise RuntimeError(f"{mode} worker failed with exit code {result.returncode}")
    stage = json.loads(result.stdout.splitlines()[-1])
    assert stage["stage"] == mode and stage["status"] == "passed"
    return stage


def rehearse(root, args, report):
    shutil.copyfile(__file__, root / "upgrade_worker.py")
    report["input_sha256"] = {
        "main": export(args.main, root / "main", tests=args.check_legacy_tests),
        "candidate": export(args.candidate, root / "candidate"),
    }
    report["schema"] = compare(root / "main", root / "candidate")
    for mode in STAGES:
        if mode == "legacy_tests" and not args.check_legacy_tests:
            continue
        report["active_stage"] = mode
        if mode == "inspect":
            backup(root / "original", root / "snapshot")
            backup(root / "snapshot", root / "upgrade")
        elif mode == "reopen":
            backup(root / "upgrade", root / "post")
        elif mode == "rollback":
            backup(root / "snapshot", root / "restore")
        report["stages"].append(invoke(root, mode))


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main", type=Path, required=True, help="Old source export")
    parser.add_argument("--candidate", type=Path, required=True, help="Proposed source export")
    parser.add_argument(
        "--output", type=Path, required=True, help="JSON report outside both exports"
    )
    parser.add_argument(
        "--check-legacy-tests",
        action="store_true",
        help="Run the original API and workflow suites against the candidate",
    )
    args = parser.parse_args()
    args.main = args.main.resolve(strict=True)
    args.candidate = args.candidate.resolve(strict=True)
    if args.output.is_symlink() or args.output.suffix != ".json":
        parser.error("Use a regular JSON report file")
    output = args.output.resolve()
    scratch = Path(tempfile.gettempdir()).resolve()
    for source in (args.main, args.candidate):
        if output.is_relative_to(source) or scratch.is_relative_to(source):
            parser.error("Output and system temporary directory must be outside both inputs")
    if output.exists() and (not output.is_file() or output.stat().st_nlink != 1):
        parser.error("Cannot overwrite a linked or non-regular file")
    report = {
        "status": "failed",
        "active_stage": "inputs",
        "stages": [],
        "scenarios": list(CASES),
        "legacy_tests_requested": args.check_legacy_tests,
        "python": sys.version.split()[0],
        "dependencies": {
            key: importlib.metadata.version(key)
            for key in (
                "langgraph",
                "langgraph-checkpoint-sqlite",
                "langgraph-checkpoint",
                "langchain-core",
                "fastapi",
                "pydantic",
            )
        },
        "limitations": [
            "in-process ASGI",
            "fake model",
            "index endpoint tested with missing meeting only",
            "rollback uses the pre-upgrade snapshot",
        ],
    }
    try:
        with tempfile.TemporaryDirectory(prefix="upgrade-", dir=scratch) as tmp:
            rehearse(Path(tmp), args, report)
        report.pop("active_stage")
        report["status"] = "passed"
    except Exception as error:
        report["error"] = type(error).__name__
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))
    if report["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertion checks must be enabled")
    if sys.argv[1:2] == ["_worker"]:
        worker(sys.argv[2])
    else:
        run()
