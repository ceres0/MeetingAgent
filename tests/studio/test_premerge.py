"""An old green build cannot approve another commit or an incomplete task replay."""

import io
import tarfile

import pytest

from scripts.public_eval import premerge


@pytest.mark.parametrize(
    "path",
    [
        b"runtime/trial.txt",
        b"data/local/input.json",
        b"docs/portfolio/private.md",
        b"tools/.env",
        b".ENV.local",
        b"work/run.db-wal",
        b"backup.sqlite3",
        b"local.CRT.pem",
    ],
)
def test_release_path_screen_covers_intermediate_names(path):
    assert not premerge.product_path(path)
    assert premerge.product_path(b".env.example")
    assert premerge.product_path(b"src/meeting_agent/studio/reader.py")


def proof():
    return {
        "url": "https://github.com/ceres0/MeetingAgent/actions/runs/123",
        "workflowName": "checks",
        "databaseId": 123,
        "headSha": "a" * 40,
        "headBranch": "release/meeting-studio",
        "status": "completed",
        "event": "push",
        "conclusion": "success",
        "jobs": [
            {
                "name": name,
                "conclusion": "success",
                "status": "completed",
                "databaseId": k,
                "url": f"https://github.com/ceres0/MeetingAgent/actions/runs/123/job/{k}",
                "steps": [
                    {"name": s, "conclusion": "success", "status": "completed"} for s in steps
                ],
            }
            for k, (name, steps) in enumerate(premerge.GATES.items(), 1)
        ],
    }


def test_release_receipt_binds_the_head_and_both_jobs():
    candidate = proof()
    assert premerge.ci_proof(candidate, "a" * 40)["head"] == "a" * 40
    for change in (
        {"headSha": "b" * 40},
        {"headBranch": "main"},
        {"workflowName": "auxiliary"},
        {"databaseId": 456},
        {"status": "in_progress"},
        {"url": "https://other.invalid/work"},
        {"event": "pull_request"},
        {"jobs": candidate["jobs"][:1]},
    ):
        with pytest.raises(ValueError):
            premerge.ci_proof(candidate | change, "a" * 40)
    candidate["jobs"][-1]["conclusion"] = "skipped"
    with pytest.raises(ValueError):
        premerge.ci_proof(candidate, "a" * 40)


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize(
    "issue", ["other_run", "absent", "skipped", "repeated", "duplicate_job", "unfinished"]
)
def test_green_ci_without_the_actual_required_step_is_not_sufficient(index, issue):
    run = proof()
    job = run["jobs"][index]
    steps = job["steps"]
    if issue == "other_run":
        job["url"] = job["url"].replace("/123/", "/124/")
    elif issue == "absent":
        steps.pop()
    elif issue == "skipped":
        steps[-1]["conclusion"] = "skipped"
    elif issue == "repeated":
        steps.append(steps[-1])
    elif issue == "duplicate_job":
        run["jobs"].append(job)
    elif issue == "unfinished":
        job["status"] = "in_progress"
    with pytest.raises(ValueError):
        premerge.ci_proof(run, run["headSha"])


def test_required_steps_exist_once_in_the_checked_workflow():
    lines = (premerge.ROOT / ".github" / "workflows" / "ci.yml").read_text().splitlines()
    for job, labels in premerge.GATES.items():
        start = lines.index("  " + job + ":") + 1
        end = next(
            (
                i
                for i in range(start, len(lines))
                if lines[i].strip() and not lines[i].startswith("    ")
            ),
            len(lines),
        )
        for label in labels:
            assert lines[start:end].count("      - name: " + label) == 1


def test_commit_archive_only_accepts_selected_regular_files(monkeypatch, tmp_path):
    def make(name, symlink=False):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as archive:
            info = tarfile.TarInfo(name)
            if symlink:
                info.type = tarfile.SYMTYPE
            archive.addfile(info)
        return buf.getvalue()

    for i, (name, link) in enumerate(
        [
            ("../outside.py", False),
            ("src/meeting_agent/../../../other", False),
            ("docs/notes.md", False),
            ("src/meeting_agent/app.py", True),
        ]
    ):
        monkeypatch.setattr(premerge, "git", lambda *args, n=name, symlink=link: make(n, symlink))
        with pytest.raises(ValueError):
            premerge.export("a" * 40, tmp_path / str(i), False)
    monkeypatch.setattr(premerge, "git", lambda *args: make("src/meeting_agent/agent.py"))
    premerge.export("b" * 40, tmp_path / "ok", False)
    assert (tmp_path / "ok/src/meeting_agent/agent.py").is_file()


def test_partial_rehearsal_does_not_count_as_a_recovered_upgrade():
    sample = {
        "schema": {"old_operations_and_existing_fields_preserved": True},
        "status": "passed",
        "input_sha256": {},
        "dependencies": {},
        "scenarios": [],
        "limitations": [],
        "stages": [
            {"stage": phase, "version": v, "tasks": count, "status": "passed"}
            for phase, v, count in zip(
                premerge.STAGES[:-1],
                ["old", "new", "new", "new", "old"],
                [2, 2, 5, 5, 5],
                strict=True,
            )
        ],
    }
    with pytest.raises(ValueError):
        premerge.validate_legacy(sample, "new")
    sample["stages"].append({"status": "passed", "stage": "legacy_tests", "tests": 25})
    assert premerge.validate_legacy(sample, "new")["passed"]
    sample["stages"][3]["tasks"] = 6
    with pytest.raises(ValueError):
        premerge.validate_legacy(sample, "new")
