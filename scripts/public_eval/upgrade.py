"""Offline upgrade rehearsal on two temporary SQLite files. Requires full Git history.

Run python -m scripts.public_eval.upgrade from the checkout. The only input is a
hard-coded synthetic meeting. Never select a pre-existing workspace directory.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from starlette.testclient import TestClient

from meeting_agent import __version__
from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel
from scripts.public_eval.collect import ROOT
from scripts.public_eval.replay import REVISIONS, check_inputs, snapshot


def exercise(root, start, expected):
    if start:
        root.mkdir(mode=0o700)
    else:
        assert root.is_dir()
    settings = Settings(_env_file=None, data_dir=root, provider="fake")
    base = "/v1/studio"

    def ok(r):
        r.raise_for_status()
        return r.json()

    with TestClient(create_app(settings, FakeModel(), offline=True)) as c:
        assert __version__ == expected
        assert c.get("/health").json()["version"] == expected
        assert "/web/studio/main.js" in c.get("/").text
        assert c.get("/web/studio/main.js").status_code == 200
        if start:
            p = ok(c.post("/v1/product/projects", json={"name": "Migration test"}))
            packet = {
                "project_id": p["project_id"],
                "title": "本地升级演练",
                "meeting_date": "2025-12-11",
                "meeting_timezone": "Asia/Shanghai",
                "parts": [
                    {"content": "Speaker 1：我负责整理对账材料，明天提交。\n小李：我来核对文稿。"}
                ],
            }
            displayed = ok(c.post(base + "/imports/preview", json=packet))
            commit = {**packet, "preview_hash": displayed["preview_hash"], "idempotency_key": "up1"}
            mid = ok(c.post(base + "/imports", json=commit))["meeting_id"]
            url = base + "/meetings/" + mid
            d = ok(c.get(url))
            v = {"base_revision": 0, "source_revision": d["source_revision"]}
            for idx, (kind, target, value) in enumerate(
                [
                    ("alias", "Speaker 1", "赵婷"),
                    ("bookmark", "t1", "1"),
                    ("memo", "meeting", "only visible internally"),
                ]
            ):
                ok(
                    c.post(
                        url + "/corrections",
                        json={
                            **v,
                            "kind": kind,
                            "target": target,
                            "value": value,
                            "idempotency_key": "edit" + str(idx),
                        },
                    )
                )
                v["base_revision"] += 1
            d = ok(c.get(url))
            items = [
                {
                    "refs": a["refs"],
                    "title": a["text"],
                    "owner": a["owner"],
                    "due_date": a["due_date"],
                }
                for a in d["minutes"]["actions"]
            ]
            plan = {**v, "items": items}
            review = ok(c.post(url + "/tasks/preview", json=plan))
            payload = {**plan, "preview_hash": review["preview_hash"], "decision": "approve"}
            receipt = ok(c.post(url + "/tasks", json=payload))
            assert receipt["created"] == 2
            tid = receipt["task_ids"][0]
            ok(
                c.patch(
                    "/v1/product/tasks/" + tid,
                    json={"base_version": 1, "patch": {"status": "in_progress"}, "reason": "test"},
                )
            )
            snapshot = {
                "url": url,
                "tid": tid,
                "payload": payload,
                "commit": commit,
                "receipt": receipt,
                "d": d,
            }
            (root / "test.json").write_text(json.dumps(snapshot))
        else:
            obj = json.loads((root / "test.json").read_text())
            url = obj["url"]
            before = obj["d"]
            d = ok(c.get(url))
            for key in (
                "meeting_id",
                "source_revision",
                "revision",
                "content_revision",
                "project_id",
                "memo",
                "changes",
            ):
                assert d[key] == before[key], key
            assert (
                d["turns"] == before["turns"]
                and d["turns"][0]["bookmark"]
                and d["turns"][0]["speaker"] == "赵婷"
            )
            assert not ok(c.post(base + "/imports", json=obj["commit"]))["created"]
            replay = ok(c.post(url + "/tasks", json=obj["payload"]))
            assert replay["replayed"] and replay["task_ids"] == obj["receipt"]["task_ids"]
            detail = ok(c.get(base + "/tasks/" + obj["tid"]))
            assert detail["status"] == "in_progress" and len(detail["history"]) == 1
            v = {"source_revision": d["source_revision"], "base_revision": d["revision"]}
            protected = ok(
                c.post(
                    url + "/export",
                    json={
                        **v,
                        "format": "markdown",
                        "mask_sensitive": True,
                        "include_evidence": True,
                    },
                )
            )
            assert "赵婷" not in protected["content"] and d["memo"] not in protected["content"]
            assert len(ok(c.get("/v1/product/tasks"))) == 2
        print(
            "validated",
            __version__,
            len(ok(c.get("/v1/product/tasks"))),
            "tasks",
            "source revision and idempotency",
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.seed:
        exercise(Path.cwd() / "fresh", True, "1.0.0")
        return
    with TemporaryDirectory(prefix="meeting-upgrade-") as temp:
        folder = Path(temp)
        base = snapshot(folder, REVISIONS["baseline"], check_inputs()["baseline"]["code"])
        env = {
            "PYTHONPATH": os.pathsep.join((str(base), str(ROOT))),
            "PATH": os.environ["PATH"],
            "PYTHONUTF8": "1",
            "HOME": temp,
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
        }
        subprocess.run(
            [sys.executable, "-m", "scripts.public_eval.upgrade", "--seed"],
            env=env,
            cwd=temp,
            check=True,
        )
        exercise(folder / "fresh", False, __version__)


if __name__ == "__main__":
    main()
