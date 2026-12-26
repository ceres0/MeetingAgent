"""Chronological playback in a disposable, offline project for each public group.

Simulate approving the named, explicitly registered rows only. Do not confirm
a single status change. Public receipts describe a record, not completed work.
"""

import argparse
import re
import tempfile
from collections import Counter
from pathlib import Path

from fastapi.testclient import TestClient

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel
from scripts.public_eval.field_archive import OUT, pinned
from scripts.public_eval.receipt_study import clean, read
from scripts.public_eval.score import fingerprint
from scripts.public_eval.sources import digest
from scripts.public_eval.summarize import write

CREATED = re.compile(r"^Created ACTION-(\d+) - (.*?) \[on (.+?) - due (\d{4}-\d\d-\d\d)\]", re.I)
LOOKUP = re.compile(r"^action-(\d+)(?::| --) (.+?) to (.+?) -- due (\d{4}-\d\d-\d\d)", re.I)
CLOSED = re.compile(r"^Closed action-(\d+)\.", re.I)
BASE = "/v1/studio"


def post(c, path, body):
    r = c.post(path, json=body)
    if r.status_code not in {200, 201}:
        raise ValueError((path.rsplit("/", 1)[-1], r.status_code, r.json().get("code")))
    return r.json()


def series(c, group, *, observer=None):
    project = post(c, "/v1/product/projects", {"name": "Local replay " + group})["project_id"]
    prior = {}
    simulated = {}
    totals = Counter()
    inputs = []
    selected = []
    for meta, path in sorted(pinned(group), key=lambda v: v[1].name):
        events = read(path)
        if not events:
            continue
        packet = {
            "project_id": project,
            "parts": [
                {"format": "html", "name": path.name, "content": path.read_text(encoding="utf-8")}
            ],
        }
        preview = post(c, BASE + "/imports/preview", packet)
        day = preview["meeting_date"]
        if not day:
            raise ValueError("missing meeting date")
        entry = post(
            c,
            BASE + "/imports",
            {**packet, "preview_hash": preview["preview_hash"], "idempotency_key": meta["sha256"]},
        )
        url = BASE + "/meetings/" + entry["meeting_id"]
        doc = c.get(url).json()
        lookups = {}
        created = {}
        leads = {v["task_id"]: v for v in doc.get("followups", [])}
        expected = set()
        for kind, actor, body in events:
            if kind != "bot" or clean(actor) != "trackbot":
                continue
            if m := CREATED.match(body):
                created[m[1]] = (day, *[clean(v) for v in m.groups()[1:]])
            elif m := LOOKUP.match(body):
                lookups[m[1]] = (clean(m[3]), clean(m[2]), m[4])
            elif m := CLOSED.fullmatch(body):
                key = m[1]
                totals["closed"] += 1
                if key not in prior or prior[key][0] >= day:
                    continue
                same = lookups.get(key) == prior[key][1:]
                totals.update(later=1, all_fields=int(same))
                inputs.append([meta["sha256"], key, same])
                if key not in simulated:
                    continue
                task = simulated[key]
                expected.add(task)
                cue = leads.get(task, {})
                options = bool(cue.get("resolutions"))
                if same:
                    totals["details_" + (cue.get("issue") or "none")] += 1
                if cue and not cue.get("registration"):
                    totals["title_only"] += 1
                totals.update(
                    eligible=1,
                    eligible_fields=int(same),
                    found=int(bool(cue)),
                    linked=int(cue.get("registration", {}).get("id") == "ACTION-" + key),
                    can_resolve=int(options),
                    unsafe=int((not same and options) or bool(cue.get("suggested"))),
                )
        totals["unrelated_resolution"] += sum(
            bool(t.get("resolutions")) and id not in expected for id, t in leads.items()
        )
        approved = []
        identifiers = []
        for a in doc["minutes"]["actions"]:
            record = a.get("source_record", {})
            actor = a.get("owner")
            if not actor or record.get("state") != "created":
                continue
            key = record["id"].split("-")[1]
            if key not in created or key in simulated or key in identifiers:
                continue
            if clean(a["text"]) != created[key][1]:
                continue
            approved.append({"title": a["text"], "owner": actor, "refs": a["refs"]})
            identifiers.append(key)
            selected.append([meta["sha256"], key, digest(a["text"]), digest(actor)])
        if approved:
            args = {
                "source_revision": doc["source_revision"],
                "base_revision": doc["revision"],
                "items": approved,
            }
            plan = post(c, url + "/tasks/preview", args)
            # Explicit simulation of a reviewer checking distinct owners,
            # original occurrences and independent filing IDs, never a bypass.
            review = plan.get("separate")
            opts = {}
            if review:
                for group_of_records in review["groups"]:
                    rows = group_of_records["records"]
                    for field in ("record", "ref", "person", "owner"):
                        if len({row[field].casefold() for row in rows}) != len(rows):
                            raise ValueError("ambiguous individual assignments")
                opts = {"separate_records": review["token"]}
                totals["separate_reviews"] += 1
            response = c.post(
                url + "/tasks",
                json={**args, "decision": "approve", "preview_hash": plan["preview_hash"], **opts},
            )
            if response.status_code == 409 and response.json().get("code") == "possible_duplicate":
                totals.update(conflict_batches=1, rejected=len(approved))
                prior.update(created)
                totals.update(meetings=1, created=len(created))
                continue
            if response.status_code != 200:
                raise ValueError((path.stem, response.status_code, response.json().get("code")))
            saved = response.json()
            for key, tid in zip(identifiers, saved["task_ids"], strict=True):
                simulated[key] = tid
        prior.update(created)
        totals.update(meetings=1, created=len(created), local=len(approved))
    if observer is not None:
        observer(project, simulated)
    rows = [t for t in c.get("/v1/product/tasks").json() if t.get("project_id") == project]
    if any(t["version"] != 1 for t in rows):
        raise ValueError("replay wrote progress")
    if len(rows) != len(set(simulated.values())):
        raise ValueError("task count mismatch")
    return {
        "observations": digest(str(inputs)),
        "selection": digest(str(selected)),
        "counts": dict(totals),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--frozen", required=True)
    args = p.parse_args()
    if not re.fullmatch(r"[\w-]{1,50}", args.run) or fingerprint() != args.frozen:
        p.error("pin product")
    dest = OUT / args.run
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    output = {"code": args.frozen}
    with tempfile.TemporaryDirectory() as folder:
        cfg = Settings(
            _env_file=None,
            data_dir=Path(folder),
            provider="fake",
            retrieval_mode="bm25",
            jev_mode="off",
            api_tokens={},
        )
        with TestClient(create_app(cfg, FakeModel(), offline=True)) as c:
            for group in ("i18n", "apa"):
                output[group] = series(c, group)
                print(group, output[group]["counts"], flush=True)
    if fingerprint() != args.frozen:
        raise ValueError("product changed")
    write(dest / "chronology.json", output)
