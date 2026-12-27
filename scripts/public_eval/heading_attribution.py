"""Independently locate body and context lines before evaluating display and attribution."""

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from unittest.mock import patch

from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document
from scripts.public_eval.heading_archive import DEST, LABEL, REV, sources


def spans(text):
    speaker = None
    cursor = 0
    following = 0
    for n, raw in enumerate(text.splitlines(keepends=True), 1):
        line = raw.rstrip("\r\n")
        start = cursor
        cursor += len(raw)
        if not line.strip():
            continue
        if m := LABEL.fullmatch(line):
            speaker = m[1].strip()
            following = 0
            yield n, "label", start, line, speaker, False
        elif line.startswith("#"):
            speaker = None
            following = 0
            yield n, "section", start, line, None, False
        elif line.lstrip().startswith(">"):
            yield n, "note", start, line, None, False
        elif speaker is not None:
            following += 1
            yield n, "speech", start, line, speaker, following > 1
        else:
            yield n, "unbound", start, line, None, False


def compare(text, mode):
    pos = list(spans(text))
    m, parts = normalize(Intake(parts=[{"name": "record.md", "format": mode, "content": text}]))
    if m.transcript != text:
        raise ValueError("source transcript changed")
    doc = document(m.model_dump(), parts, [])
    stats = Counter(files=1, segments=len(doc["turns"]))
    context = defaultdict(list)
    for row in doc.get("source_context", []):
        context[row["line"]].append(row["text"])
    index = 0
    keep = True
    all_bound = True
    refs = doc["turns"]
    for n, kind, start, line, owner, extra in pos:
        stop = start + len(line)
        rows = []
        while index < len(refs) and refs[index]["char_start"] < stop:
            t = refs[index]
            if not start <= t["char_start"] < t["char_end"] <= stop:
                raise ValueError("reference crosses a source line")
            if t["quote"] != text[t["char_start"] : t["char_end"]]:
                raise ValueError("citation text changed")
            rows.append(t)
            index += 1
        quotes = "".join(r["quote"] for r in rows)
        keep = keep and "".join((quotes + "".join(context[n])).split()) == "".join(line.split())
        stats[kind] += 1
        if kind in ("note", "section", "label"):
            stats[kind + "_as_voice"] += int(bool(rows))
            stats[kind + "_bound"] += int(any(t.get("speaker") for t in rows))
            continue
        stats["body_windows"] += len(rows)
        exact = bool(rows) and "".join("".join(t["text"] for t in rows).split()) == "".join(
            line.split()
        )
        stats["body_same"] += int(exact)
        if kind == "unbound":
            stats["unexpected_assignment"] += int(any(r["speaker"] is not None for r in rows))
            continue
        if owner == "決議" and mode == "speaker_md":
            stats["resolution_body"] += 1
            stats["resolution_retained"] += int(
                exact and all(not r["speaker"] and r.get("decision_line") for r in rows)
            )
        bound = exact and all(r["speaker"] == owner for r in rows)
        stats["bound"] += int(bound)
        stats["incorrect_label"] += int(any(t["speaker"] not in (None, owner) for t in rows))
        if extra:
            stats["later"] += 1
            stats["later_bound"] += int(bound)
        all_bound = all_bound and bound
    if index != len(refs):
        raise ValueError("unused reference")
    stats["all_content"] = int(keep)
    stats["all_bound"] = int(all_bound)
    return stats


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("name", choices=["initial", "trial", "current"])
    p.add_argument("--split", choices=["dev", "review", "all"], default="all")
    a = p.parse_args()
    totals = {}
    counts = Counter()
    for group, oid, body in sources(counts):
        if a.split not in ("all", group):
            continue
        stats, inputs = totals.setdefault(group, (Counter(), hashlib.sha256()))
        inputs.update(oid.encode())
        if a.name == "trial":
            with patch("meeting_agent.studio.markdown_speakers._BULLET", re.compile("(?!)")):
                stats.update(compare(body, "speaker_md"))
        else:
            stats.update(compare(body, "text" if a.name == "initial" else "speaker_md"))
    DEST.mkdir(parents=True, exist_ok=True)
    for group, (stats, inputs) in totals.items():
        data = {"source": REV, "inputs": inputs.hexdigest(), "stats": dict(stats)}
        f = DEST / f"assign-{a.name}-{group}.json"
        blob = json.dumps(data, indent=2, sort_keys=True) + "\n"
        if a.name == "initial" and f.exists() and blob != f.read_text():
            raise ValueError("changed baseline")
        f.write_text(blob)
        print(group, stats)


if __name__ == "__main__":
    main()
