"""Read the pinned public SCS minutes as data only. Do not check out, render or follow links."""

import argparse
import hashlib
import json
import re
import subprocess
import tempfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from meeting_agent.storage import Store
from meeting_agent.studio.api import SCHEMA
from meeting_agent.studio.continuity import Agenda, brief
from scripts.public_eval.brief_topics import RECORDS, SPACE, insert
from scripts.public_eval.field_archive import HOME

REV = "533d6b537f07dd476bcf4f4da23083f3430e2b5a"
REPO = HOME / "scs-minutes"
REFERENCE = re.compile(
    r"\bhttps?://github\.com/([-a-z0-9_.]+)/([-a-z0-9_.]+)/(issues|pull)/([1-9]\d{0,9})(?![a-z0-9_])",
    re.I,
)
TEST = {"sig-standardization", "iaas", "ops", "sig-central-api", "sig-documentation", "sig-release"}
CANCEL = re.compile(
    r"^\s*#{1,5}.+(no meeting|cancelled|canceled|holiday|will not take place)", re.I | re.M
)


def git(*args, stdin=None):
    return subprocess.check_output(
        ["git", "--no-replace-objects", "-C", str(REPO), *args], input=stdin, timeout=60
    )


def files():
    paths = []
    for row in git("ls-tree", "-r", "-l", REV).decode().splitlines():
        attr, name = row.split("\t", 1)
        mode, kind, oid, n = attr.split()
        if (
            mode == "100644"
            and kind == "blob"
            and re.fullmatch(r"[a-z0-9-]+/\d{8}[.]md", name)
            and int(n) <= 128000
        ):
            paths.append((name, oid, int(n)))
    if len(paths) != 878:
        raise ValueError("changed inventory")
    data = git("cat-file", "--batch", stdin=b"".join(oid.encode() + b"\n" for _, oid, _ in paths))
    at = 0
    for name, oid, n in paths:
        i = data.index(b"\n", at) + 1
        if data[at:i].decode().strip() != f"{oid} blob {n}":
            raise ValueError("incorrect source")
        body = data[i : i + n]
        at = i + n + 1
        if hashlib.sha1(b"blob " + str(n).encode() + b"\x00" + body).hexdigest() != oid:
            raise ValueError("wrong blob")
        yield name, oid, body.decode("utf-8-sig")


def mentions(text):
    return {(m[1].casefold(), m[2].casefold(), m[4]) for m in REFERENCE.finditer(text)}


def prepare(store):
    seen = set()
    projects = {}
    documents = {}
    counts = Counter()
    gold = defaultdict(lambda: defaultdict(list))
    signature = hashlib.sha256()
    for name, oid, body in files():
        if oid in seen:
            counts.update(duplicate=1)
            continue
        seen.add(oid)
        family, filename = name.split("/")
        split = "test" if family in TEST else "dev"
        day = datetime.strptime(filename[:8], "%Y%m%d").date().isoformat()
        if family not in projects:
            projects[family] = store.create_project(SPACE, family)["project_id"]
        doc = insert(store, projects[family], oid, body, day)
        mid = doc["meeting_id"]
        refs = mentions(body)
        all_visible = set().union(*(mentions(t["text"]) for t in doc["turns"]))
        signature.update((name + ":" + oid + "\n").encode("utf-8"))
        counts.update(
            files=1,
            turns=len(doc["turns"]),
            short=int(len(body.strip()) < 200),
            empty=int(not body.strip()),
            notice=int(bool(CANCEL.search(body))),
            linked=int(bool(refs)),
            markers=len(refs),
            missing_in_import=len(refs - all_visible),
        )
        documents[mid] = {t["id"]: t["text"] for t in doc["turns"]}
        for ticket in sorted(refs):
            gold[split][(family, ticket)].append(mid)
    counts.update(groups=len(projects))
    if counts["files"] != 870 or counts["markers"] != 2857 or counts["groups"] != 19:
        raise ValueError("wrong group count")
    return projects, gold, documents, dict(counts), signature.hexdigest()


def prompt(ticket):
    owner, repo, number = ticket
    return owner + "/" + repo + "#" + number


def evaluate(store, data, partition, arm):
    projects, gold, documents, inventory, signature = data
    totals = Counter()
    for (family, ticket), mids in sorted(gold[partition].items()):
        title = prompt(ticket)
        kwargs = {"project_id": projects[family], "topics": [title]}
        if arm == "manual":
            kwargs["meeting_ids"] = list(dict.fromkeys([mids[0], mids[-1]]))
        if arm in {"broader", "scoped"}:
            kwargs["include_history"] = True
        if arm == "scoped":
            kwargs["meeting_ids"] = [mids[-1]]
        r = brief(store, SPACE, Agenda(**kwargs))
        selected = {m["meeting_id"] for m in r["meetings"]}
        rows = r["topics"][0]["evidence"]
        if len(rows) > 12 or ("meeting_ids" in kwargs and selected != set(kwargs["meeting_ids"])):
            raise ValueError("budget or scope error")
        actual = set()
        readable = set()
        for hit in rows:
            m = hit["meeting_id"]
            if m not in selected:
                raise ValueError("evidence outside selected set")
            raw = documents[m][hit["ref"]]
            links = mentions(raw)
            if m in mids and ticket in links:
                actual.add(m)
                totals.update(valid=1)
                if ticket in mentions(hit["text"]):
                    readable.add(m)
                    totals.update(readable=1)
            else:
                totals.update(unsupported=1)
                if hit.get("kind") == "reference_short" and title in hit["text"].casefold():
                    totals.update(short_only=1)
                if m not in mids:
                    totals.update(other_record=1)
                if any(k[2] == ticket[2] and k != ticket for k in links):
                    totals.update(same_number=1)
        totals.update(
            questions=1,
            records=len(mids),
            repeated=int(len(mids) > 1),
            selected=len(selected),
            empty=int(not rows),
            rows=len(rows),
            any_link=int(bool(actual)),
            visible=int(bool(readable)),
            latest_selected=int(mids[-1] in selected),
            first_selected=int(mids[0] in selected),
            latest=int(mids[-1] in actual),
            first=int(mids[0] in actual),
            both=int(len(mids) > 1 and {mids[0], mids[-1]} <= actual),
            both_visible=int(len(mids) > 1 and {mids[0], mids[-1]} <= readable),
            latest_visible=int(mids[-1] in readable),
            oldest_visible=int(mids[0] in readable),
            all_links=len(actual),
            all_visible=len(readable),
        )
        if totals["questions"] % 100 == 0:
            print(partition, arm, totals["questions"], flush=True)
    return {"source": REV, "fingerprint": signature, "inventory": inventory, "counts": dict(totals)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label")
    p.add_argument("split", choices=["dev", "test"])
    p.add_argument("arms", nargs="+", choices=["original", "manual", "broader", "scoped"])
    args = p.parse_args()
    if not re.fullmatch("[a-z0-9]{1,24}", args.label):
        raise ValueError("invalid label")
    RECORDS.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        store = Store(Path(d) / "issues.sqlite")
        try:
            with store._connection() as db:
                db.executescript(SCHEMA)
            data = prepare(store)
            print("inventory", data[3], flush=True)
            for arm in args.arms:
                result = RECORDS / f"issues-{args.label}-{args.split}-{arm}.json"
                if result.exists():
                    raise ValueError("existing results")
                response = evaluate(store, data, args.split, arm)
                with result.open("x") as f:
                    json.dump(response, f, indent=2)
                print(args.label, args.split, arm, response["counts"], flush=True)
        finally:
            store.close()


if __name__ == "__main__":
    main()
