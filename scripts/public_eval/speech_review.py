"""Arm-hidden review of a new year's unmarked action proposals. Offline only."""

import argparse
import json
import re
from collections import Counter

from scripts.public_eval.bootstrap import PUBLIC
from scripts.public_eval.collect import HOME, sha
from scripts.public_eval.score import build, fingerprint, minutes
from scripts.public_eval.sources import DATA, chat_record, digest
from scripts.public_eval.summarize import load, write

ROUND = HOME / "runs/speech-review"
LABELS = {"C": "concrete", "H": "meeting_operation", "T": "tentative", "U": "unclear"}
TAG = re.compile(r"^(?:#\w+|(?:action(?: item)?|todo)\s*[:：])", re.I)


def source():
    seen = set()
    for row in load(PUBLIC / "outofsample.json")["files"]:
        path = DATA / row["path"]
        if (
            path.parent != DATA / "outofsample"
            or sha(path) != row["sha256"]
            or row["sha256"] in seen
        ):
            raise ValueError("Incorrect input, duplicate, or data changed")
        seen.add(row["sha256"])
        yield chat_record(path, "opendev", path.name.split(".")[0], "external")


def key(meeting, position):
    return digest("commit-review:" + meeting + ":" + str(position))[:20]


def redact(text, speakers):
    text = re.sub(r"https?://\S+|[\w.+-]+@[\w.]+\.\w+|\b\d{6,}\b", "[link]", text)
    if speakers:
        text = re.sub(
            r"(?<!\w)@?(?:" + "|".join(re.escape(n) for n in speakers) + r")(?!\w)",
            "[user]",
            text,
            flags=re.I,
        )
    return text


def score(arm):
    manifest = load(PUBLIC / "freeze-next.json")
    if fingerprint() != manifest[arm]:
        raise ValueError("not the frozen arm")
    entries = {"actions": set(), "review": set()}
    totals = Counter()
    for r in source():
        doc, projection = build(r)
        by_id = {t["id"]: t for t in doc["turns"]}
        result = minutes.local_minutes(doc)
        raw = {ref for item in result["actions"] for ref in item["refs"]}
        unmarked = {projection[t] for t in raw if not TAG.match(by_id[t]["text"])}
        totals.update(
            records=1,
            marked=len(r.labels["actions"]),
            marked_hit=len(r.labels["actions"] & {projection[t] for t in raw}),
            unmarked=len(unmarked),
        )
        entries["actions"].update(key(r.uid, i) for i in unmarked)
        entries["review"].update(
            key(r.uid, projection[cue["ref"]]) for cue in result["review_cues"]
        )
    return {
        **{k: sorted(v) for k, v in entries.items()},
        "totals": dict(totals),
        "code": fingerprint(),
    }


def sample(a, b):
    return sorted(set(a["actions"]) | set(b["actions"]))[:100]


def questionnaire(ids):
    rows = {}
    for r in source():
        d, projection = build(r)
        people = sorted(d["speakers"], key=lambda k: (-len(k), k))
        turns = d["turns"]
        for i, t in enumerate(turns):
            k = key(r.uid, projection[t["id"]])
            if k not in ids or k in rows:
                continue
            rows[k] = {
                "id": k,
                "before": redact(turns[i - 1]["text"], people)[:100] if i else "",
                "current": redact(t["text"], people),
                "after": redact(turns[i + 1]["text"], people)[:100] if i + 1 < len(turns) else "",
            }
    return [rows[k] for k in ids]


def report(a, b, labels):
    ids = sample(a, b)
    if [item["id"] for item in labels] != ids or any(
        item["label"] not in LABELS for item in labels
    ):
        raise ValueError("Incomplete or unpaired review")
    result = {
        "labels": LABELS,
        "population": len(set(a["actions"]) | set(b["actions"])),
        "sample": len(ids),
    }
    for arm, s in [("baseline", a), ("candidate", b)]:
        groups = Counter()
        for row in labels:
            destination = (
                "task"
                if row["id"] in s["actions"]
                else "review"
                if row["id"] in s["review"]
                else "absent"
            )
            groups[destination + "_" + row["label"]] += 1
        result[arm] = {"code": s["code"], "all": s["totals"], "reviewed": dict(groups)}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["baseline", "candidate", "prepare", "label", "report"])
    parser.add_argument("--labels")
    args = parser.parse_args()
    ROUND.mkdir(exist_ok=True, parents=True, mode=0o700)
    if args.stage in {"baseline", "candidate"}:
        data = score(args.stage)
        write(ROUND / (args.stage + ".json"), data)
        return
    a, b = [load(ROUND / (k + ".json")) for k in ("baseline", "candidate")]
    ids = sample(a, b)
    if args.stage == "prepare":
        write(ROUND / "review.json", questionnaire(ids))
        print("sample size", len(ids))
        return
    if args.stage == "label":
        tags = "".join((args.labels or "").split())
        if len(tags) != len(ids) or set(tags) - LABELS.keys():
            parser.error("one C H T U label is needed per row")
        write(
            PUBLIC / "review-next.json",
            [{"id": k, "label": tag} for k, tag in zip(ids, tags, strict=True)],
        )
    print(json.dumps(report(a, b, load(PUBLIC / "review-next.json")), indent=2))


if __name__ == "__main__":
    main()
