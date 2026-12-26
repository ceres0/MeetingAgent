"""Run offline refactor tests and derive per-case evidence from actual pytest reports.

The supplied JSON remains an immutable specification, never a test result. Test
docstrings declare AT IDs and verification layers; reviewers must inspect those
assertions rather than treating the declarations as proof of completeness.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import os
import platform
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class EvidenceRecorder:
    def __init__(self):
        self.tests: dict[str, dict] = {}

    def pytest_collection_modifyitems(self, items):
        for item in items:
            doc = inspect.getdoc(item.obj) or ""
            self.tests[item.nodeid] = {
                "nodeid": item.nodeid,
                "case_ids": sorted(set(re.findall(r"\bAT-\d{3}\b", doc))),
                "layers": sorted(set(re.findall(r"\bL[1-4]\b", doc))),
                "assertion_description": doc,
                "status": "not_run", "phases": [],
            }

    def pytest_collectreport(self, report):
        # Module-level importorskip has no collected test item. Keep those skips
        # visible so machine counts agree with pytest/JUnit instead of vanishing.
        if report.skipped or report.failed:
            self.tests[report.nodeid] = {
                "nodeid": report.nodeid, "case_ids": [], "layers": [],
                "assertion_description": "Collection result; no test body executed.",
                "status": "skipped" if report.skipped else "failed",
                "phases": [{"phase": "collection", "outcome": report.outcome}],
                "collection_detail": str(report.longrepr),
            }

    def pytest_runtest_logreport(self, report):
        entry = self.tests.get(report.nodeid)
        if entry is None:
            return
        entry["phases"].append({"phase": report.when, "outcome": report.outcome,
                                "duration_seconds": report.duration})
        if report.failed:
            entry["status"] = "failed"
            sys.stderr.write(f"\nFAILED_NODE {report.nodeid} ({report.when})\n")
            # Pytest may show locals only if explicitly asked; the runner never
            # passes --showlocals. Tests use synthetic data and fake providers.
            entry["failure"] = report.longreprtext
        elif entry["status"] != "failed":
            if report.skipped:
                entry["status"] = "skipped"
            elif report.when == "call":
                entry["status"] = "passed"


def case_results(spec: dict, tests: list[dict]) -> list[dict]:
    cases = []
    for case in spec["cases"]:
        attached = [test for test in tests if case["id"] in test["case_ids"]]
        layers = {}
        for layer in ("L1", "L2", "L3", "L4"):
            evidence = [test for test in attached if layer in test["layers"]]
            statuses = {test["status"] for test in evidence}
            if layer == "L4":
                status = "not_run"
                reason = "No authorized, bounded real-model evaluation was run. Offline results do not establish semantic accuracy."
            elif "failed" in statuses:
                status, reason = "failed", "At least one mapped test failed."
            elif "not_run" in statuses or not evidence:
                status, reason = "not_run", "No completed test evidence for this layer."
            elif "skipped" in statuses:
                status, reason = "skipped", "Skipped evidence is not a pass."
            else:
                status, reason = "passed", "Mapped offline tests passed; inspect the linked assertions for scope."
            layers[layer] = {"required": layer in case["validation_layers"], "status": status,
                             "tests": [test["nodeid"] for test in evidence], "reason": reason}
        required_offline = [layers[layer]["status"] for layer in case["validation_layers"] if layer != "L4"]
        offline = ("passed" if required_offline and all(x == "passed" for x in required_offline)
                   else "failed" if "failed" in required_offline else "partial")
        cases.append({"id": case["id"], "title": case["title"], "milestone": case["milestone"],
                      "fixture_ids": case["fixture_ids"], "required_assertions": case["assertions"],
                      "offline_status": offline, "layers": layers})
    return cases


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "reports/refactor/acceptance.json")
    parser.add_argument("--test", action="append", help="Optional pytest node IDs; otherwise all refactor tests.")
    args = parser.parse_args()
    import pytest

    spec_path = ROOT / "docs/refactor_plan/acceptance_cases.json"
    fixtures_path = ROOT / "docs/refactor_plan/synthetic_meetings.json"
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    assert len(spec["cases"]) == spec["case_count"] == 50
    tests = args.test or [str(path.relative_to(ROOT)) for path in sorted((ROOT / "tests").glob("test_refactor_*.py"))]
    if not tests:
        parser.error("No refactor tests found; refusing to create an empty successful report")
    recorder = EvidenceRecorder()
    started = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat()
    command = ["-q", *tests, "--tb=short", f"--junitxml={args.output.with_suffix('.xml')}"]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    code = pytest.main(command, plugins=[recorder])
    records = list(recorder.tests.values())
    known = {case["id"] for case in spec["cases"]}
    unknown = sorted({case for test in records for case in test["case_ids"]} - known)
    if unknown:
        raise ValueError(f"Unknown acceptance IDs: {unknown}")
    source_paths = sorted({*ROOT.glob("src/meeting_agent/*.py"), *ROOT.glob("tests/test_refactor_*.py"),
                           ROOT / "pyproject.toml", ROOT / "uv.lock", Path(__file__).resolve()})
    manifest = {str(path.relative_to(ROOT)): digest(path) for path in source_paths}
    report = {
        "artifact_type": "executed_offline_acceptance_evidence", "spec_version": spec["spec_version"],
        "started_at": started, "finished_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
        "python": sys.version, "platform": platform.platform(), "pytest": pytest.__version__,
        "command": [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]],
        "pytest_arguments": command, "pytest_exit_code": int(code),
        "git_head": os.environ.get("REFACTOR_GIT_HEAD") or subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "source_manifest_sha256": hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest(),
        "source_manifest": manifest,
        "spec_sha256": digest(spec_path), "fixtures_sha256": digest(fixtures_path),
        "provider": "fake/scripted ModelPort; no real-model calls",
        "counts": {status: sum(test["status"] == status for test in records)
                   for status in ("passed", "failed", "skipped", "not_run")},
        "mapping_method": "AT IDs and layers in test docstrings, followed by manual assertion review in ACCEPTANCE_REPORT.md",
        "cases": case_results(spec, records), "tests": records,
    }
    write_json(args.output, report)
    print(json.dumps({"report": str(args.output), "counts": report["counts"],
                      "pytest_exit_code": int(code)}, ensure_ascii=False))
    return int(code)


if __name__ == "__main__":
    raise SystemExit(main())
