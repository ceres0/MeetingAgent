"""Check actual offline entry points in a fresh directory with all external sockets denied."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch


def child():
    root = Path(__file__).resolve().parents[2]
    scratch = Path.cwd()
    if not (
        scratch.name.startswith("meeting-start-")
        and scratch == Path.home().resolve()
        and Path(os.environ["AGENT_DATA_DIR"]).resolve() == scratch / "work"
        and not any(scratch.iterdir())
    ):
        raise RuntimeError("use the parent launcher")
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(root / "src"))
    from scripts.public_eval.check_legacy_upgrade import MEETING, offline_guard

    sys.addaudithook(offline_guard)
    from fastapi.testclient import TestClient
    from typer.testing import CliRunner

    from meeting_agent import __version__
    from meeting_agent.cli import app
    from meeting_agent.config import Settings
    from meeting_agent.provider import FakeModel, make_model
    from scripts.public_eval.enterprise_verify import require

    require(Path.cwd() != root and not Path(".env").exists(), "not isolated")
    runner = CliRunner()
    config = Settings(_env_file=None)
    result = {"version": __version__, "provider": config.provider}
    require(config.provider == "mimo", "inspect new provider selection")
    try:
        make_model(config)
    except (ValueError, RuntimeError):
        result["unspecified_without_credentials"] = "blocked"
    else:
        raise ValueError("default provider unexpectedly made a client")
    # Credentials here are invalid fixtures to check precedence. The worker
    # sees neither the project .env nor the caller's environment.
    settings = {
        "HARNESS_PROVIDER": "mimo",
        "MIMO_API_KEY": "fixture-value",
        "BOHRIUM_API_KEY": "fixture-value",
        "FEISHU_APP_ID": "fixture-id",
        "FEISHU_APP_SECRET": "fixture-only",
        "FEISHU_TASKLIST_GUID": "00000000-0000-4000-8000-000000000001",
    }

    def launch(args, environment):
        record = {}

        def capture(api, **kwargs):
            require(
                kwargs.get("host") == "127.0.0.1"
                and kwargs.get("workers") == 1
                and kwargs.get("proxy_headers") is False,
                "unexpected server binding",
            )
            with TestClient(api) as c:
                info = c.get("/v1/studio/library").json()
                require(c.get("/health").json()["version"] == __version__, "different package")
                record["cloud_available"] = info["gateway"]["available"]
                require(isinstance(api.state.workflow.model, FakeModel), "unexpected live model")
                record["delivery"] = api.state.feishu.status()["configured"]
                record["status"] = "passed"

        with patch("uvicorn.run", side_effect=capture) as server:
            r = runner.invoke(app, args, env=environment)
            require(not r.exception and server.call_count == 1, "unexpected launch result")
            if "--fake" in args and "--offline" not in args:
                require("--fake 仅替换" in r.output, "missing start warning")
        return record

    result["studio_offline"] = launch(["studio", "--offline"], settings)
    result["serve_fake"] = launch(["serve", "--fake"], {})
    result["serve_fake_with_gateway_key"] = launch(["serve", "--fake"], settings)
    require(
        not result["studio_offline"]["cloud_available"]
        and not result["serve_fake"]["cloud_available"],
        "offline exposure",
    )
    legacy = result["serve_fake_with_gateway_key"]
    require(legacy["cloud_available"] and legacy["delivery"], "legacy opt-in unavailable")
    for name, flags in (("serve_offline", ["--offline"]), ("serve_both", ["--offline", "--fake"])):
        result[name] = launch(["serve", *flags], settings)
    for name in ("serve_offline", "serve_both", "studio_offline"):
        require(
            not result[name]["cloud_available"] and not result[name]["delivery"],
            "external tool available offline",
        )
    for name, args in [
        ("conflicting_modes", ["studio", "--offline", "--mimo"]),
        ("outside_without_tokens", ["serve", "--host", "0.0.0.0", "--fake"]),
    ]:
        with patch("uvicorn.run") as server:
            r = runner.invoke(app, args)
            require(r.exit_code == 2 and not server.called, "incompatible mode not rejected")
            result[name] = "blocked"
    path = Path("meeting.json")
    path.write_text(json.dumps(MEETING))
    r = runner.invoke(app, ["ingest", str(path)])
    require(not r.exception, "ingest failed")
    mid = json.loads(r.stdout)["meeting_id"]
    for n, (args, env) in enumerate([(["--fake"], settings), ([], {"HARNESS_PROVIDER": "fake"})]):
        r = runner.invoke(
            app,
            ["run", mid, "确认负责人及期限", "--actions", "--key", "probe-" + str(n), *args],
            env=env,
        )
        require(
            not r.exception and json.loads(r.stdout)["status"] == "awaiting_approval",
            "offline run failed",
        )
    result["run_fake"] = result["run_explicit_environment"] = "awaiting_approval"
    print(json.dumps(result, sort_keys=True))


def main():
    with tempfile.TemporaryDirectory(prefix="meeting-start-") as directory:
        env = {
            "HOME": directory,
            "TMPDIR": directory,
            "PATH": os.defpath,
            "AGENT_DATA_DIR": str(Path(directory) / "work"),
        }
        ret = subprocess.run(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--child"],
            cwd=directory,
            env=env,
            capture_output=True,
            timeout=90,
            text=True,
        )
        if ret.returncode:
            # Do not copy arbitrary configuration errors to the release report.
            raise RuntimeError(
                "launcher verification failed: " + ret.stderr.splitlines()[-1].split(":")[0]
            )
        print(json.dumps(json.loads(ret.stdout.splitlines()[-1]), sort_keys=True))


if __name__ == "__main__":
    if sys.argv[1:] == ["--child"]:
        child()
    else:
        main()
