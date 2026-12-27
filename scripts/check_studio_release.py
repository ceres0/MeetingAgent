"""Fail a release with version drift, stale OpenAPI or missing studio assets."""

import argparse
import json
import tomllib
from pathlib import Path

from meeting_agent import __version__
from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write-api", action="store_true", help="Refresh docs/openapi.json from the local schema."
    )
    args = parser.parse_args()
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    packages = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
    locked = next(p["version"] for p in packages if p["name"] == project["name"])
    app = create_app(
        Settings(_env_file=None, provider="fake", retrieval_mode="bm25", jev_mode="off"),
        FakeModel(),
        offline=True,
    )
    api = app.openapi()
    current = next(
        line.split()[1]
        for line in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
        if line.startswith("## ")
    )
    versions = [
        __version__,
        app.version,
        project["version"],
        locked,
        api["info"]["version"],
        current,
    ]
    if len(set(versions)) != 1:
        parser.error(
            "Version mismatch: check package, app, pyproject.toml, lock and first changelog entry."
        )
    path = ROOT / "docs/openapi.json"
    if args.write_api:
        path.write_text(json.dumps(api, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if json.loads(path.read_text(encoding="utf-8")) != api:
        parser.error("OpenAPI is stale. Run scripts/check_studio_release.py --write-api.")
    web = ROOT / "src/meeting_agent/web/studio"
    for name in (
        "index.html",
        "mark.svg",
        "main.js",
        "audio.js",
        "rewriting.js",
        "wording.js",
        "selection.js",
        "speakers.js",
        "terms.js",
        "archive.js",
        "brief.js",
        "inquiry.js",
        "backlog.js",
        "tour.js",
        "tour.css",
        "storefront.svg",
        "collections.js",
        "outcomes.js",
        "recording.js",
        "pages.js",
        "word.js",
        "word-groups.js",
        "source-lines.js",
        "spoken-work.js",
        "base.css",
        "meeting.css",
        "workspace.css",
    ):
        if not (web / name).is_file():
            parser.error("Missing web asset: " + name)
    print(json.dumps({"version": __version__, "api_paths": len(api["paths"]), "status": "passed"}))


if __name__ == "__main__":
    main()
