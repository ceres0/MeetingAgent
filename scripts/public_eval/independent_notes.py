"""Read two independent snapshots of public technical minutes. Only collect aggregate counts."""

import argparse
import hashlib
import json
import re
import subprocess
from collections import Counter
from datetime import date

from scripts.public_eval.field_archive import HOME
from scripts.public_eval.handwritten import (
    DEST,
    Intake,
    document,
    events,
    local_minutes,
    normalize,
    privacy,
)

VERSIONS = {
    "node_tsc": "f79333a493cd0382d6f0bc12cf3686b40f31dcda",
    "wasm_notes": "13d4db304e02df2d1b745b5ecda39c756f75b92f",
}
CUTOFF = date(2026, 12, 26)


def archive(name):
    def git(*args, stdin=None):
        return subprocess.check_output(
            ["git", "--no-replace-objects", "-C", str(HOME / name), *args], input=stdin, timeout=60
        )

    paths = []
    for entry in git("ls-tree", "-r", "-l", VERSIONS[name]).decode().splitlines():
        tag, path = entry.split("\t", 1)
        mode, kind, oid, count = tag.split()
        if mode != "100644" or kind != "blob" or not path.endswith(".md") or int(count) > 300000:
            continue
        if name == "node_tsc" and not path.startswith("meetings/"):
            continue
        paths.append((path, oid, int(count)))
    if len(paths) != {"node_tsc": 400, "wasm_notes": 930}[name]:
        raise ValueError("different repository")
    blob = git("cat-file", "--batch", stdin=b"".join(sha.encode() + b"\n" for _, sha, _ in paths))
    at = 0
    for path, sha, n in paths:
        i = blob.index(b"\n", at) + 1
        body = blob[i : i + n]
        if (
            blob[at:i].decode().strip() != f"{sha} blob {n}"
            or hashlib.sha1(b"blob " + str(n).encode() + b"\x00" + body).hexdigest() != sha
        ):
            raise ValueError("source mismatch")
        at = i + n + 1
        if name == "node_tsc":
            found = re.search(r"/(\d{4}-\d{2}-\d{2})(?:-V\d)?\.md$", path)
        else:
            found = re.search(r"/(20\d\d)/[-A-Za-z_]+-(?:20\d\d-)?(\d\d-\d\d)\.md$", path)
        ds = "-".join(found.groups()) if found else ""
        try:
            day = date.fromisoformat(ds)
        except ValueError:
            day = None
        try:
            payload = body.decode("utf-8-sig")
        except UnicodeError:
            payload = None
        yield day, sha, payload


NOTICE = re.compile(
    r"^(?:[^\n]{0,30}(?:meeting|session)[ \t-]+(?:is |was )?(?:cancelled|canceled)|[# *-]*(?:meeting )?(?:cancelled|canceled|no meeting)\b)",
    re.I | re.M,
)
NOTES = re.compile(
    r"^[ \t]*#{1,6}\s*(?:meeting\s+)?(?:minutes|meeting[ -]notes|notes|discussion)[ \t]*[:.]?[ \t]*$",
    re.I | re.M,
)
PRESENT = re.compile(r"^[ \t]*#{1,6}\s*present[ \t]*[:.]?[ \t]*$", re.I | re.M)


def eligible(name, body):
    if body is None:
        return "encoding"
    if NOTICE.search(body):
        return "notice"
    if m := NOTES.search(body):
        text = re.sub(r"https?://\S+", "", body[m.end() :])
        if sum(ch.isalnum() for ch in text) >= 300:
            return "minutes"
    if name == "node_tsc" and (p := PRESENT.search(body)):
        section = re.split(r"(?m)^\s*#{1,6}\s+", body[p.end() :], maxsplit=1)[0]
        if len(re.findall(r"(?m)^\s*[-*]\s+\S+", section)) >= 2 and len(body) > 1000:
            return "attendance"
    return "weak"


def records(name, stats):
    seen = set()
    for day, sha, body in archive(name):
        reason = (
            "unknown"
            if day is None
            else "future"
            if day > CUTOFF
            else "duplicate"
            if sha in seen
            else eligible(name, body)
        )
        if day is not None and day <= CUTOFF:
            seen.add(sha)
        stats[reason] += 1
        if reason in {"minutes", "attendance"}:
            yield sha, body


def evaluate(name, section):
    stats = Counter()
    digest = hashlib.sha256()
    totals = Counter()
    for sha, body in records(name, stats):
        packet = Intake(
            title="Public minutes", parts=[{"name": "record.md", "format": "text", "content": body}]
        )
        source, parts = normalize(packet)
        doc = document(
            {
                **source.model_dump(mode="json"),
                "source_revision": hashlib.sha256(body.encode()).hexdigest(),
            },
            parts,
            [],
        )
        digest.update(sha.encode())
        if section == "events":
            totals.update(events(source.transcript, doc, local_minutes(doc)))
        else:
            totals.update(privacy(source.transcript, doc))
    return {
        "source": VERSIONS[name],
        "inventory": dict(stats),
        "input": digest.hexdigest(),
        "counts": dict(totals),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label")
    p.add_argument("section", choices=["privacy", "events"])
    p.add_argument("--source", choices=VERSIONS)
    args = p.parse_args()
    if not re.fullmatch("[0-9a-z]{1,24}", args.label):
        raise ValueError("label")
    DEST.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in [args.source] if args.source else VERSIONS:
        dest = DEST / f"{args.section}-{name}-{args.label}.json"
        if dest.exists():
            raise ValueError("prior trial")
        data = evaluate(name, args.section)
        with dest.open("x") as f:
            json.dump(data, f, indent=2)
        print(name, data["inventory"], data["counts"], flush=True)


if __name__ == "__main__":
    main()
