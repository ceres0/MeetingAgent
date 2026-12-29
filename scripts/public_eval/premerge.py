"""Bind local checks to a pair of Git commits. Never update a ref or merge a branch.

Run only from a trusted checkout of the release branch. The two heads must
already be fetched. Optional CI proof is a supplied GitHub CLI JSON export.
The report contains no commit messages, local paths, meeting data or credentials.
"""

import argparse
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REF = "release/meeting-studio"
STAGES = ("seed", "inspect", "recover", "reopen", "rollback", "legacy_tests")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def git(*args):
    return subprocess.run(
        ["git", "--no-replace-objects", *args],
        cwd=ROOT,
        check=True,
        capture_output=True,
        timeout=120,
    ).stdout


def one(*args):
    return git(*args).decode("ascii").strip()


def product_path(path):
    # Check removed and renamed files, too. A clean tip cannot make an
    # accidental publication in an earlier commit disappear.
    lower = path.lower()
    name = lower.rsplit(b"/", 1)[-1]
    return not (
        lower.startswith((b"runtime/", b"data/local/", b"docs/portfolio/", b"output/"))
        or name.endswith((b".db", b".sqlite", b".sqlite3", b".pem", b".key", b".p12", b".whl"))
        or name == b".env"
        or (name.startswith(b".env.") and lower != b".env.example")
        or name.endswith((b".db-wal", b".db-shm", b".sqlite-wal", b".sqlite-shm"))
    )


def current():
    require(one("branch", "--show-current") == REF, "select the screened release worktree")
    require(not git("status", "--porcelain", "--untracked-files=no"), "uncommitted tracked changes")
    main = one("rev-parse", "--verify", "refs/remotes/origin/main^{commit}")
    head = one("rev-parse", "--verify", "HEAD^{commit}")
    git("merge-base", "--is-ancestor", main, head)
    git("diff", "--check", main, head)
    delta = git("diff", "--name-only", "-z", main, head).split(b"\0")
    touched = set(
        git(
            "log",
            "--no-renames",
            "--format=",
            "--name-only",
            "-z",
            "--diff-merges=separate",
            main + ".." + head,
        ).split(b"\0")
    )
    touched.discard(b"")
    require(all(map(product_path, touched.union(delta))), "review non-product paths")
    merged = one("merge-tree", "--write-tree", main, head)
    candidate = one("rev-parse", head + "^{tree}")
    require(merged == candidate, "tree differs from candidate")
    return {
        "base": main,
        "head": head,
        "tree": candidate,
        "merge_matches": True,
        "commits": int(one("rev-list", "--count", main + ".." + head)),
        "changed_paths": sum(bool(v) for v in delta),
        "historical_paths": len(touched),
    }


def export(commit, root, legacy):
    # Only the package, API and (for the old baseline) its two regression
    # suites. Do not run shell-expanded paths or unpack arbitrary tar members.
    tests = ["tests/test_api.py", "tests/test_workflow.py"] if legacy else []
    blob = git("archive", "--format=tar", commit, "src/meeting_agent", "docs/openapi.json", *tests)
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:") as tar:
        for member in tar:
            if member.isdir():
                continue
            p = root / member.name
            require(
                member.isfile()
                and p.resolve().is_relative_to(root)
                and (
                    member.name.startswith("src/meeting_agent/")
                    or member.name in ["docs/openapi.json", *tests]
                ),
                "unexpected member",
            )
            p.parent.mkdir(exist_ok=True, parents=True)
            with tar.extractfile(member) as src, p.open("xb") as dst:
                dst.write(src.read())


def validate_legacy(data, version):
    require(
        data["status"] == "passed"
        and data["schema"]["old_operations_and_existing_fields_preserved"],
        "contract check failed",
    )
    stages = data["stages"]
    require(
        tuple(s["stage"] for s in stages) == STAGES
        and all(s["status"] == "passed" for s in stages),
        "missing upgrade stage",
    )
    require(all(stages[i]["version"] == version for i in (1, 2, 3)), "candidate mismatch")
    require(stages[0]["version"] == stages[4]["version"], "unexpected rollback build")
    require(
        [s["tasks"] for s in stages[:5]] == [2, 2, 5, 5, 5] and stages[5]["tests"] >= 25,
        "task or old suite regression",
    )
    return {
        "passed": True,
        "schema": data["schema"],
        "source_digests": data["input_sha256"],
        "old_tests": stages[-1]["tests"],
        "scenarios": data["scenarios"],
        "stages": [s["stage"] for s in stages],
        "task_counts": [s["tasks"] for s in stages[:5]],
        "environment": data["dependencies"],
        "limits": data["limitations"],
    }


def ci_proof(receipt, head):
    require(
        receipt["headSha"] == head
        and receipt["headBranch"] == REF
        and receipt["status"] == "completed"
        and receipt["conclusion"] == "success"
        and receipt["event"] == "push",
        "CI head or workflow not successful",
    )
    require(
        re.fullmatch(r"https://github\.com/ceres0/MeetingAgent/actions/runs/\d+", receipt["url"]),
        "unrecognized run",
    )
    jobs = {j["name"]: j["conclusion"] for j in receipt["jobs"]}
    require(
        set(jobs) >= {"offline", "studio-browser"}
        and all(j["conclusion"] == "success" for j in receipt["jobs"]),
        "missing CI job",
    )
    return {
        "url": receipt["url"],
        "head": head,
        "jobs": {k: jobs[k] for k in ("offline", "studio-browser")},
    }


def execute(*arguments):
    p = subprocess.run(
        [sys.executable, "-I", "-B", *map(str, arguments)],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=1100,
    )
    return json.loads(p.stdout.splitlines()[-1])


def inspect(ci=None):
    refs = current()
    version = tomllib.loads(git("show", refs["head"] + ":pyproject.toml").decode())["project"][
        "version"
    ]
    result = {"git": refs, "version": version}
    if ci:
        require(
            one("rev-parse", "refs/remotes/origin/" + REF) == refs["head"],
            "local tracking head moved",
        )
        result["ci"] = ci_proof(json.loads(ci.read_bytes()), refs["head"])
    with tempfile.TemporaryDirectory(prefix="meeting-candidate-") as dest:
        root = Path(dest).resolve()
        export(refs["base"], root / "base", True)
        export(refs["head"], root / "proposed", False)
        data = execute(
            ROOT / "scripts/public_eval/check_legacy_upgrade.py",
            "--main",
            root / "base",
            "--candidate",
            root / "proposed",
            "--check-legacy-tests",
            "--output",
            root / "check.json",
        )
        result["upgrade"] = validate_legacy(data, version)
    flags = execute(ROOT / "scripts/public_eval/check_launch_modes.py")
    require(flags["version"] == version, "different launch build")
    result["launch"] = flags
    require(current() == refs, "checkout changed during rehearsal")
    if ci:
        require(
            one("rev-parse", "refs/remotes/origin/" + REF) == refs["head"],
            "tracking head moved during rehearsal",
        )
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--ci",
        type=Path,
        help="Optional fresh gh run view JSON. Recheck remote refs before merging.",
    )
    p.add_argument("--output", type=Path, required=True, help="New report file outside checkout")
    a = p.parse_args()
    output = a.output.resolve()
    require(
        not output.exists() and not a.output.is_symlink() and not output.is_relative_to(ROOT),
        "use a new file outside the source checkout",
    )
    receipt = inspect(a.ci)
    with output.open("x", encoding="utf-8") as f:
        json.dump(receipt, f, ensure_ascii=False, sort_keys=True, indent=2)
        f.write("\n")
    print(
        receipt["version"],
        receipt["git"]["head"],
        receipt["upgrade"]["old_tests"],
        "old tests passed",
        "CI bound" if a.ci else "local only",
    )


if __name__ == "__main__":
    main()
