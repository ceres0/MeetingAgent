"""A running server must not load new entry points or scripts from an edited checkout."""

import shutil
from pathlib import Path

from fastapi.testclient import TestClient

import meeting_agent.api as api
from meeting_agent import __version__
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel


def test_release_static_modules_survive_in_place_source_updates(tmp_path, monkeypatch):
    original = Path(api.__file__).parent
    target = tmp_path / "package"
    shutil.copytree(original / "web", target / "web")
    monkeypatch.setattr(api, "__file__", str(target / "api.py"))
    cfg = Settings(_env_file=None, data_dir=tmp_path / "data", provider="fake")
    # Change the on-disk client before even the first request reaches this app.
    app = api.create_app(cfg, FakeModel(), offline=True)
    marker = b"next-release-for-test"
    for name in ("studio/index.html", "index.html", "studio/assistant.js", "studio/base.css"):
        (target / "web" / name).write_bytes(marker)
    with TestClient(app) as c:
        for url in (
            "/",
            "/classic",
            "/meetings/sample",
            "/web/studio/base.css",
            "/web/studio/assistant.js",
        ):
            response = c.get(url)
            assert response.status_code == 200 and response.content != marker
            assert response.headers["X-Meeting-Studio-Version"] == __version__
        url = "/web/studio/assistant.js"
        js = c.get(url)
        assert js.content == (original / "web/studio/assistant.js").read_bytes()
        old_etag = js.headers["etag"]
        assert js.headers["content-type"].startswith("text/javascript")
        assert js.headers["cache-control"] == "no-cache"
        assert c.get(url, headers={"If-None-Match": "W/" + old_etag}).status_code == 304
        head = c.head(url)
        assert head.status_code == 200 and not head.content
        assert head.headers["content-length"] == str(len(js.content))
        assert c.get("/web/studio/missing.js").status_code == 404
    with TestClient(api.create_app(cfg, FakeModel(), offline=True)) as c:
        updated = c.get(url, headers={"If-None-Match": old_etag})
        assert updated.status_code == 200 and updated.content == marker
        assert updated.headers["etag"] != old_etag and c.get("/").content == marker


def test_cached_assets_exclude_unrelated_files(tmp_path):
    root = tmp_path / "web"
    sub = root / "studio"
    sub.mkdir(parents=True)
    (sub / "index.html").write_text("ok")
    (sub / ".env").write_text("not-an-asset")
    (root / "notes.txt").write_text("not-an-asset")
    assert set(api._web_bundle(root)) == {"studio/index.html"}
