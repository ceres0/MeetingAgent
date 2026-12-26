"""Stress authored minute fields with controlled identifiers, partial titles and table rows."""

import argparse
import hashlib
import json
import re
from collections import Counter

from meeting_agent.studio.minutes import answer
from scripts.public_eval.community_topics import (
    ROOT,
    blocks,
    cases,
    entries,
    first_hit,
    intake,
    key,
)

_WORDS = re.compile(r"(?<![\w.-])(?:[a-zA-Z][a-zA-Z\d._-]{4,})(?![\w.-])|[\u3400-\u9fff]{6,10}")
_ROW = re.compile(r"^\s*\|\s*No\.?\s*(\d+)\s*\|([^|]+)\|([^|]+)\|\s*$", re.I)


def attempts(split):
    results = {
        k: Counter()
        for k in ("both_fields", "short_title", "ambiguous", "mismatch", "two_topics", "table")
    }
    fingerprint = hashlib.sha256()
    misses = []

    def record(category, q, success, **data):
        results[category].update(queries=1, passed=int(success), **data)
        fingerprint.update(json.dumps([category, source.blob, q]).encode())
        if not success:
            misses.append((source.key, category))

    for source, _, lines, reference in cases(split):
        doc, minutes = intake("".join(lines), source)
        starts = []
        total = 0
        for x in lines:
            starts.append(total)
            total += len(x)

        def match(row, field, starts=starts, lines=lines, doc=doc):
            if not row["fields"].get(field):
                return None
            i, value = row["fields"][field][0]
            which = starts[i] + lines[i].index(value)
            return next(t["id"] for t in doc["turns"] if t["char_start"] <= which < t["char_end"])

        targets = {(b["number"], key(b["title"])): b for b in blocks(lines)}
        eligible = []
        for ref in reference:
            b = targets.get((ref["number"], key(ref["title"])))
            if not b or not b["fields"].get("outcome") or not ref["fields"].get("outcome"):
                continue
            if key(b["fields"]["outcome"][0][1]) != key(ref["fields"]["outcome"][0][1]):
                continue
            eligible.append((b, match(b, "outcome"), match(b, "pending")))
        used = set()
        for j, (b, decision, pending) in enumerate(eligible):
            n = b["number"]
            if pending:
                q = f"第{n}项议题，结论和遗留问题都列一下。"
                out = answer(doc, q, minutes)
                ids = {m["refs"][0] for m in out["items"]}
                record("both_fields", q, not out["insufficient"] and {decision, pending} <= ids)
            candidates = sorted(_WORDS.findall(b["title"]), key=lambda x: -len(x))
            for phrase in candidates:
                if len(phrase) >= len(b["title"]) - 1:
                    continue
                # Exclude textual collisions in all topics, including unpaired ones.
                hits = sum(
                    phrase.casefold() in item["title"].casefold() for item in targets.values()
                )
                if hits != 1:
                    continue
                q = f"「{phrase}」的会议结论是什么？"
                result = answer(doc, q, minutes)
                record(
                    "short_title",
                    q,
                    not result["insufficient"] and result["items"][0]["refs"][0] == decision,
                )
                break
            for phrase in candidates:
                if phrase in used:
                    continue
                if sum(phrase.casefold() in v["title"].casefold() for v in targets.values()) < 2:
                    continue
                if any(key(v["title"]) == key(phrase) for v in targets.values()):
                    continue
                used.add(phrase)
                q = f"「{phrase}」的会议结论是什么？"
                out = answer(doc, q, minutes)
                record("ambiguous", q, out["insufficient"] and not out["items"])
                break
            if j + 1 == len(eligible):
                continue
            other, other_ref, _ = eligible[j + 1]
            if key(b["title"]) == key(other["title"]):
                continue
            q = f"议题{n}「{other['title']}」的结论是什么？"
            out = answer(doc, q, minutes)
            record("mismatch", q, out["insufficient"] and not out["items"])
            q = f"议题{n}和议题{other['number']}分别有什么结论？"
            out = answer(doc, q, minutes)
            ids = [m["refs"][0] for m in out["items"]]
            record("two_topics", q, not out["insufficient"] and ids[:2] == [decision, other_ref])

    for source in entries():
        if not source.path.startswith("meeting-notes/") or not source.size:
            continue
        if split != ("dev" if source.path.split("/")[-1][:4] <= "2022" else "test"):
            continue
        text = source.text()
        if "议题编号" not in text or "会议纪要" not in text:
            continue
        matches = [m for line in text.splitlines() if (m := _ROW.fullmatch(line))]
        nums = Counter(m[1] for m in matches)
        if not matches:
            continue
        doc, minutes = intake(text, source)
        for row in matches:
            if nums[row[1]] != 1 or not key(row[3]):
                continue
            offset = text.index(row[0]) + row.start(3)
            if offset < len(text) and text[offset].isspace():
                offset += len(row[3]) - len(row[3].lstrip())
            q = f"No{row[1]} 的会议纪要里写了什么？"
            evidence = re.sub(r"<br\s*/?>", " ", row[3], flags=re.I)
            result = first_hit(doc, minutes, q, offset, evidence)
            record("table", q, result["hit"], citations=result["citation"])
    return {"signature": fingerprint.hexdigest(), "results": results}, misses


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label")
    p.add_argument("split", choices=["dev", "test"])
    args = p.parse_args()
    if not re.fullmatch(r"[a-z0-9]+", args.label):
        raise ValueError("unexpected destination")
    report, misses = attempts(args.split)
    path = ROOT / "topics" / ("controls-" + args.label + "-" + args.split + ".json")
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with path.open("x") as f:
        json.dump(report, f, indent=2)
    with path.with_suffix(".misses").open("x") as f:
        json.dump(misses, f)
    print(json.dumps(report))
