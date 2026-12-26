"""Freeze new source identities before algorithm development, without opening source text."""

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path


def main():
    roots = [
        Path(x)
        for x in (
            "reports",
            "scripts",
            "tests",
            "docs",
            "data/eval",
            "data/local/meeting-corpus/evaluation",
        )
    ]
    used = set()
    hashes = {}
    for root in roots:
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix not in {
                ".json",
                ".jsonl",
                ".md",
                ".py",
                ".csv",
                ".txt",
            }:
                continue
            raw = path.read_bytes()
            try:
                text = raw.decode()
            except UnicodeDecodeError:
                continue
            hashes[str(path)] = hashlib.sha256(raw).hexdigest()
            used.update(
                "ami:" + m.upper()
                for m in re.findall(r"\b(?:ami[-:])?((?:ES|IS|TS)\d{4})[a-d]\b", text, re.I)
            )
            used.update(
                "ami:" + m.upper() for m in re.findall(r"ami:((?:ES|IS|TS)\d{4})\b", text, re.I)
            )
            used.update("vcsum:" + m for m in re.findall(r"vcsum[-:](\d{5,})\b", text, re.I))
    rows = [
        json.loads(line)
        for line in Path("data/local/meeting-corpus/prepared/records.jsonl")
        .read_text()
        .splitlines()
    ]
    eligible = [
        r
        for r in rows
        if r["source_corpus"] in ("ami", "vcsum")
        and r["importable"]
        and r["visibility"] == "public"
        and 8000 <= r["transcript_chars"] <= 24000
        and r["group_id"] not in used
    ]
    selected = []
    groups = set()
    for corpus in ("ami", "vcsum"):
        for row in sorted(
            [r for r in eligible if r["source_corpus"] == corpus],
            key=lambda r: (
                r["source_id"].endswith("a") if corpus == "ami" else False,
                r["record_id"],
            ),
        ):
            if row["group_id"] in groups:
                continue
            selected.append(
                {
                    k: row[k]
                    for k in (
                        "record_id",
                        "source_corpus",
                        "group_id",
                        "language",
                        "meeting_file",
                        "transcript_chars",
                        "transcript_sha256",
                        "source_split",
                    )
                }
            )
            groups.add(row["group_id"])
            if sum(s["source_corpus"] == corpus for s in selected) == 2:
                break
    assert len(selected) == 4
    report = {
        "frozen_at": datetime.now(UTC).isoformat(),
        "stage": "source selection before new algorithm code; transcript bodies not opened",
        "rule": "public importable unused source groups,8k-24k chars;2AMI preferring non-a and2VCSum in ID order",
        "selected": selected,
        "excluded_groups": sorted(used),
        "history_file_hashes": hashes,
        "review_protocol": {
            "author": "same agent after final algorithm/profile freeze",
            "human_verified": False,
            "questions_per_meeting": {"answerable": 2, "absent": 1},
            "necessary_facts": "two facts per answerable question; exact source spans, no chunk/rank consultation",
            "gold": "agent-authored/source-checked; no threshold/model changes after source questions are opened",
            "final_run": "one frozen comparison against B0 and R1; future tuning makes this set used validation",
            "limitations": "source-separated local test, not human blind annotation; cannot exclude unknown pretraining or external history",
        },
    }
    path = Path("data/local/meeting-corpus/evaluation/retrieval-next-holdout-v3.selection.json")
    with path.open("x") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(
        json.dumps(
            {"selected": selected, "history_files": len(hashes), "eligible_count": len(eligible)},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
