"""Check date conflict hints and the consistency of speaker labels on real files."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document
from meeting_agent.studio.written import dates, preview_speakers
from scripts.public_eval.collect import sha
from scripts.public_eval.community_archive import MANIFEST, PUBLIC, entries

REPORT = PUBLIC / "written-metadata.json"
KEY = re.compile(r"议题[0-9一二三四五六七八九十]+|会议结论|遗留问题")


def measure():
    totals = Counter()
    conflicts = []
    for item in entries():
        if item.collection or item.sidecar or not item.size:
            continue
        name = Path(item.path).name
        text = item.text()
        m, p = normalize(Intake(parts=[{"name": name, "content": text}]))
        before = Counter(t.speaker for t in m.segments if t.speaker)
        after = document(m.model_dump(mode="json"), p, [])["speakers"]
        totals.update(
            files=1,
            presenter_before=before["汇报人"],
            presenter_after=after.get("汇报人", 0),
            labels_before=sum(v for k, v in before.items() if KEY.fullmatch(k)),
            labels_after=sum(v for k, v in after.items() if KEY.fullmatch(k)),
            matching_views=int(after == preview_speakers(m, p)),
        )
        if m.transcript != text.removeprefix("\ufeff"):
            raise ValueError("lost original")
        hint = dates(name, text)
        if hint:
            totals.update(
                hints=1,
                file=int(bool(hint["file_date"])),
                heading=int(bool(hint["heading_date"])),
                both=int(bool(hint["file_date"] and hint["heading_date"])),
                conflicts=int(hint["conflict"]),
            )
            if hint["conflict"]:
                conflicts.append(item.key)
    return {"manifest": sha(MANIFEST), "counts": totals, "review_ids": conflicts}


def check(d):
    c = d["counts"]
    ids = {e.key for e in entries()}
    if (
        d["manifest"] != sha(MANIFEST)
        or not set(d["review_ids"]) <= ids
        or not c["files"] == c["matching_views"] == 649
        or c["presenter_after"] != 0
        or c["labels_after"] != 0
        or c["presenter_before"] != 1403
        or c["labels_before"] != 561
        or not 0 < c["conflicts"] == len(d["review_ids"]) <= c["both"]
        or c["file"] + c["heading"] - c["both"] != c["hints"]
    ):
        raise ValueError("metadata counts")
    print(dict(c))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    p.add_argument("--replay", action="store_true")
    args = p.parse_args()
    if args.write or args.replay:
        result = measure()
        check(result)
        if args.write:
            with REPORT.open("x") as f:
                json.dump(result, f, indent=2)
                f.write("\n")
        elif result != json.loads(REPORT.read_text()):
            raise ValueError("changed evidence")
    else:
        check(json.loads(REPORT.read_text()))
