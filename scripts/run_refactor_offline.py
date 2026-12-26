"""Freeze current code without credentials/data/local, then execute offline tests.

Example: .venv/bin/python scripts/run_refactor_offline.py --all
The isolated snapshot is retained for reproduction; no live database is opened.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import runpy
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_child(output: Path, all_tests: bool) -> None:
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT / "src"))
    from meeting_agent.config import Settings

    for field in Settings.model_fields.values():
        alias = field.validation_alias
        names = [alias] if isinstance(alias, str) else getattr(alias, "choices", [])
        for name in names:
            os.environ.pop(name, None)
    for name in list(os.environ):
        if any(word in name.upper() for word in ("API_KEY", "TOKEN", "SECRET", "PASSWORD")):
            os.environ.pop(name, None)
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def check_local(address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError("Offline verification forbids external network connections")

    def connect(sock, address):
        check_local(address)
        return original_connect(sock, address)

    def connect_ex(sock, address):
        check_local(address)
        return original_connect_ex(sock, address)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    sys.argv = [str(ROOT / "scripts/refactor_acceptance.py"), "--output", str(output)]
    if all_tests:
        sys.argv += ["--test", "tests"]
    runpy.run_path(str(ROOT / "scripts/refactor_acceptance.py"), run_name="__main__")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="Also run all original tests.")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    output = (args.output or ROOT / "reports/refactor" / ("regression.json" if args.all else "acceptance.json")).resolve()
    if args.child:
        run_child(output, args.all)
        return 0
    snapshot = Path(tempfile.mkdtemp(prefix="meetingagent-refactor-verify-"))
    for relative in ("src", "tests", "scripts", "data/eval", "data/examples", "docs/refactor_plan",
                     "reports/chunking-boundaries-v3/source"):
        source = ROOT / relative
        if source.is_dir():
            shutil.copytree(source, snapshot / relative,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"))
    for relative in ("pyproject.toml", "uv.lock", "README.md", ".env.example", "requirements-reranker.txt"):
        shutil.copy2(ROOT / relative, snapshot / relative)
    manifest = {str(path.relative_to(snapshot)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(snapshot.rglob("*")) if path.is_file()}
    output.parent.mkdir(parents=True, exist_ok=True)
    environment = dict(os.environ)
    environment["REFACTOR_GIT_HEAD"] = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    command = [sys.executable, str(snapshot / "scripts/run_refactor_offline.py"),
               "--child", "--output", str(output)] + (["--all"] if args.all else [])
    (output.with_suffix(".snapshot.json")).write_text(json.dumps({
        "snapshot": str(snapshot), "command": command, "source_manifest": manifest,
        "excluded": [".env", "runtime", "data/local", "credentials", "live databases"],
        "network": "pytest process blocks non-loopback connects; integration subprocesses explicitly use fake/scripted ModelPort",
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with output.with_suffix(".log").open("w", encoding="utf-8") as log:
        result = subprocess.run(command, cwd=snapshot, env=environment, stdout=log,
                                stderr=subprocess.STDOUT, check=False)
    print(json.dumps({"snapshot": str(snapshot), "report": str(output),
                      "log": str(output.with_suffix('.log')), "exit_code": result.returncode}))
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
