"""Fields from annual minutes are held outside the individual file under test."""

import argparse
import hashlib
import json
import re
import unicodedata
from collections import Counter
from datetime import date

from meeting_agent import __version__
from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document
from scripts.public_eval.collect import sha
from scripts.public_eval.community_archive import MANIFEST, PUBLIC, ROOT, entries

Y = PUBLIC / "community-external-first.json"

HEADING = re.compile(r"^\*\*议题\s*([0-9一二三四五六七八九十]+)\s*[、.：:，\s]\s*(.+?)\**$")
STAMP = re.compile(r"((?:19|20)\d\d)[-年/._]\s*(\d\d?)[-月/._]\s*(\d\d?)")
FIELD = re.compile(r"^(会议结论|遗留问题)\s*[：:]\s*(.*)$")
CHINESE = "零一二三四五六七八九十"
CATEGORIES = ["number", "title", "pending"]


def number(v):
    if v.isdecimal():
        return int(v)
    a, ten, b = v.partition("十")
    if not ten:
        return CHINESE.index(v)
    return (CHINESE.index(a) if a else 1) * 10 + (CHINESE.index(b) if b else 0)


def key(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())


def when(v):
    m = STAMP.search(v)
    if not m:
        return None
    try:
        return date(*map(int, m.groups())).isoformat()
    except ValueError:
        return None


def blocks(lines):
    matches = [(i, m) for i, v in enumerate(lines) if (m := HEADING.match(v.strip()))]
    for j, (i, m) in enumerate(matches):
        stop = matches[j + 1][0] if j + 1 < len(matches) else len(lines)
        fields = {}
        current = None
        for k in range(i + 1, stop):
            x = lines[k].strip()
            if not x:
                continue
            match = FIELD.match(x)
            if match:
                current = "pending" if match[1] == "遗留问题" else "outcome"
                fields.setdefault(current, [])
                x = match[2]
            if current and x and key(x):
                fields[current].append((k, x))
        yield {"number": number(m[1]), "title": m[2].strip("* "), "line": i, "fields": fields}


def refs():
    answers = {}
    truth = json.loads(Y.read_text())
    for source in entries():
        if source.key not in truth:
            continue
        lines = source.text().splitlines()
        label = truth[source.key]
        for i, n in enumerate(label["starts"]):
            d = label["dates"][i]
            stop = label["starts"][i + 1] - 1 if i + 1 < len(label["starts"]) else len(lines)
            if d in answers:
                raise ValueError("duplicate reference day")
            answers[d] = list(blocks(lines[n - 1 : stop]))
    return answers


def cases(split):
    references = refs()
    for source in entries():
        if source.collection or not source.path.startswith("sig/sig_architecture/meetings/"):
            continue
        day = when(source.path)
        if not day or not "2021" <= day[:4] <= "2024":
            continue
        if split != ("dev" if day[:4] <= "2022" else "test"):
            continue
        lines = source.text().splitlines(keepends=True)
        stamp = when(lines[0])
        if stamp != day:

            def signature(items):
                return [(v["number"], key(v["title"])) for v in items]

            full = signature(blocks(lines))
            candidates = [
                references[d]
                for d in {stamp, day}
                if d in references and signature(references[d]) == full
            ]
            annual = candidates[0] if full and len(candidates) == 1 else []
        else:
            annual = references.get(stamp, [])
        yield source, stamp, lines, annual


def intake(content, source):
    packet = Intake(
        parts=[{"name": source.path.split("/")[-1], "format": "text", "content": content}]
    )
    meeting, parts = normalize(packet)
    doc = document(meeting.model_dump(mode="json"), parts, [])
    return doc, local_minutes(doc)


def first_hit(doc, minutes, q, offset, body):
    result = answer(doc, q, minutes)
    if result["insufficient"] or not result["items"]:
        return Counter(queries=1, abstained=1)
    first = result["items"][0]
    ref = first["refs"][0]
    turn = next(t for t in doc["turns"] if t["id"] == ref)
    cited = turn["char_start"] <= offset < turn["char_end"]
    included = key(body)[:32] in key(first["text"])
    return Counter(queries=1, hit=int(cited and included), citation=int(cited), answered=1)


def evaluate(split):
    counts = Counter()
    first = {name: Counter() for name in CATEGORIES}
    sig = hashlib.sha256()
    missed = []
    for source, day, lines, reference in cases(split):
        doc, minutes = intake("".join(lines), source)
        starts = []
        pos = 0
        for line in lines:
            starts.append(pos)
            pos += len(line)
        matched = {}
        for block in blocks(lines):
            index = (block["number"], key(block["title"]))
            if index in matched:
                raise ValueError("ambiguous title")
            matched[index] = block
        bogus = {
            s
            for s in doc["speakers"]
            if re.fullmatch(
                r"汇报人|报告人|会议结论|遗留问题|议题[0-9一二三四五六七八九十]+|主持人|联系人|纪要人|记录人",
                s,
            )
        }
        counts.update(
            files=1,
            date_found=int(bool(reference)),
            file_date_diff=int(day != when(source.path)),
            topics=len(reference),
            in_input=len(matched),
            fake_speaker_lines=sum(doc["speakers"][n] for n in bogus),
            with_fake_speaker=int(bool(bogus)),
            actions=len(minutes["actions"]),
            decisions=len(minutes["decisions"]),
        )
        removed = False

        def probe(q, rows, cumulative):
            val = answer(rows[0], q, rows[1])
            counts.update(
                {
                    cumulative: 1,
                    cumulative + "_abstained": int(val["insufficient"] and not val["items"]),
                }
            )

        probe("议题9999的会议结论是什么？", (doc, minutes), "absent")
        for target in reference:
            n = target["number"]
            name = target["title"]
            actual = matched.get((n, key(name)))
            if not actual:
                counts.update(unmatched_title=1)
                continue
            counts.update(aligned_titles=1)
            for field in ("outcome", "pending"):
                original = target["fields"].get(field)
                local = actual["fields"].get(field)
                if not original:
                    counts.update({"no_" + field: 1})
                    continue
                if not local or key(original[0][1]) != key(local[0][1]):
                    counts.update({"unaligned_" + field: 1})
                    continue
                i, value = local[0]
                offset = starts[i] + lines[i].index(value)
                sig.update(json.dumps([source.blob, i, n, field, offset], sort_keys=True).encode())
                tasks = (
                    {
                        "number": f"议题{n}的会议结论是什么？",
                        "title": f"「{name}」的会议结论是什么？",
                    }
                    if field == "outcome"
                    else {"pending": f"议题{n}的遗留问题是什么？"}
                )
                for kind, q in tasks.items():
                    result = first_hit(doc, minutes, q, offset, value)
                    first[kind].update(result)
                    if not result["hit"]:
                        missed.append((source.key, actual["line"] + 1, i + 1, kind))
                if field == "outcome" and not removed:
                    edited = lines.copy()
                    for line_no, body in local:
                        edited[line_no] = edited[line_no].replace(body, "", 1)
                    probe(tasks["number"], intake("".join(edited), source), "removed")
                    removed = True
    return {"counts": counts, "results": first, "signature": sig.hexdigest()}, missed


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--label", required=True)
    p.add_argument("--split", default="dev", choices=["dev", "test"])
    args = p.parse_args()
    if not re.fullmatch("[a-z0-9]{1,22}", args.label):
        raise ValueError("bad label")
    output = ROOT / "topics"
    output.mkdir(exist_ok=True, mode=0o700)
    target = output / f"{args.label}-{args.split}.json"
    if target.exists():
        raise ValueError("retain previous outputs")
    result, misses = evaluate(args.split)
    result.update(version=__version__, sources=sha(MANIFEST), yearbook=sha(Y))
    print(json.dumps(result), flush=True)
    with target.open("x") as f:
        json.dump(result, f, indent=2)
    with target.with_suffix(".misses").open("x") as f:
        json.dump(misses, f)


if __name__ == "__main__":
    main()
