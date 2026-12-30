"""Fail a release with version drift, stale OpenAPI or missing studio assets."""

import argparse
import json
import re
import tomllib
import zipfile
from pathlib import Path

from meeting_agent import __version__
from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel

ROOT = Path(__file__).resolve().parents[1]


def reachable_files(web):
    """Check static, locally hosted Studio imports, including transitive ES modules."""
    web = web.resolve()
    pending = [web / "index.html"]
    found = set()
    while pending:
        path = pending.pop().resolve()
        if path in found:
            continue
        if not path.is_relative_to(web) or not path.is_file():
            raise ValueError("unresolved local asset " + path.name)
        found.add(path)
        if path.suffix not in (".html", ".js", ".css"):
            continue
        text = path.read_text(encoding="utf-8")
        for name in re.findall(
            r"""(?:from\s+|import\s*(?:\(\s*)?|src\s*=\s*|href\s*=\s*)["']((?:\.\.?/|/web/studio/)[^"']+)["']""",
            text,
        ):
            target = name.partition("?")[0].partition("#")[0]
            pending.append(
                web / target.removeprefix("/web/studio/")
                if target.startswith("/web/studio/")
                else path.parent / target
            )
    return {v.relative_to(web).as_posix() for v in found}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write-api", action="store_true", help="Refresh docs/openapi.json from the local schema."
    )
    parser.add_argument(
        "--wheel",
        type=Path,
        help="Compare Studio modules and imported web assets with a built wheel.",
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
    required = {
        "index.html",
        "assistant.js",
        "review-sentence.js",
        "review-answer.js",
        "review-draft.js",
        "review-pair.js",
        "review-source.js",
        "mark.svg",
        "main.js",
        "audio.js",
        "rewriting.js",
        "wording.js",
        "quote-search.js",
        "speaker-search.js",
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
    }
    try:
        reached = reachable_files(web)
    except ValueError as exc:
        parser.error(str(exc))
    if (
        not {
            "main.js",
            "assistant.js",
            "review-sentence.js",
            "review-answer.js",
            "review-draft.js",
            "review-pair.js",
            "review-source.js",
        }
        <= reached
    ):
        parser.error("Multi-turn review not imported from Studio")
    for name in sorted(required | reached):
        if not (web / name).is_file():
            parser.error("Missing web asset: " + name)
    if args.wheel:
        package = web.parents[1]
        modules = {v.relative_to(package).as_posix() for v in (package / "studio").rglob("*.py")}
        files = (
            modules
            | {"web/studio/" + name for name in required | reached}
            | {"cli.py", "__init__.py"}
        )
        with zipfile.ZipFile(args.wheel) as archive:
            for name in sorted(files):
                if archive.read("meeting_agent/" + name) != (package / name).read_bytes():
                    parser.error("wheel content differs from " + name)
    print(json.dumps({"version": __version__, "api_paths": len(api["paths"]), "status": "passed"}))


if __name__ == "__main__":
    main()
