"""Same original PDF questions, independent PDFium boundaries and two actual intake modes."""

import argparse
import json
import re
from collections import Counter

from meeting_agent.studio.pdf_import import convert_pdf
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document
from scripts.public_eval.field_archive import HOME, OUT, pinned
from scripts.public_eval.pdf_study import OFF_TOPIC, content, label, letters
from scripts.public_eval.score import fingerprint, minutes
from scripts.public_eval.sources import digest
from scripts.public_eval.summarize import load, write

_Q = re.compile(
    r"^(?:[（(]?\d{1,3}\s*(?:[、)）]|[.．](?!\d))\s*(?:[问問]\s*[:：])?|(?:问题|問|问|提问|Q)\s*[一二三四五六七八九十0-9]{0,4}\s*[:：、])\s*",
    re.I,
)


def reference(name, pages):
    """Compute positions before looking at either product representation."""
    text = []
    events = []
    offset = 0
    for p in pages:
        for line in content(name, p):
            person = label(name, line)
            if person:
                if name == "fed":
                    body = line[line.index(".") + 1 :].strip()
                    event = "answer" if person.startswith("chair") else "question"
                else:
                    body = line
                    event = "answer"
            elif name == "ir" and (m := _Q.match(line)):
                event = "question"
                body = line[m.end() :]
            else:
                body = line
                event = None
            if event:
                events.append([event, offset, []])
            if events:
                events[-1][-1].append(body)
            raw = letters(line)
            offset += len(raw)
            text.append(raw)
    stream = "".join(text)
    pairs = []
    for i, (kind, start, body) in enumerate(events[:-1]):
        if kind != "question" or events[i + 1][0] != "answer":
            continue
        q = (" " if name == "fed" else "").join(body).strip()
        if not re.search(r"[?？]", q) or not 8 <= len(q) <= 1500:
            continue
        begin = events[i + 1][1]
        end = events[i + 2][1] if i + 2 < len(events) else len(stream)
        if end - begin >= 12:
            pairs.append((q, start, begin, end))
    return stream, pairs


def align(stream, doc):
    """Unique anchors only. Repeated or very short utterances can remain unresolved."""
    result = {}
    for turn in doc["turns"]:
        raw = letters(turn["quote"])
        for x in (raw, raw[:48], raw[-48:]):
            if len(x) < 8:
                break
            a = stream.find(x)
            if a >= 0 and stream.find(x, a + 1) < 0:
                result[turn["id"]] = (a, a + len(x))
                break
    return result


def import_doc(pages, paste):
    part = (
        {"format": "text", "content": "\n".join(pages)}
        if paste
        else {"format": "pdf_text", "content": json.dumps({"pages": pages}, ensure_ascii=False)}
    )
    m, p = normalize(Intake(parts=[part]))
    return document(m.model_dump(mode="json"), p, [])


def metric(doc, stream, pairs):
    locations = align(stream, doc)
    result = Counter()
    summary = minutes.local_minutes(doc)

    def inside(ref, a, b):
        if ref not in locations:
            return False
        left, right = locations[ref]
        return max(0, min(right, b) - max(left, a)) > (right - left) * 0.5

    for q, start, begin, end in pairs:
        response = minutes.answer(doc, q, summary)
        refs = [ref for item in response["items"] for ref in item["refs"]]
        result.update(
            n=1,
            first=int(bool(refs and inside(refs[0], begin, end))),
            five=int(any(inside(ref, begin, end) for ref in refs[:5])),
            prompt_first=int(bool(refs and inside(refs[0], start, begin))),
            request_repeat=int(bool(response.get("clarification_requested"))),
            by_order=int(bool(refs and response["items"][0].get("turn_order"))),
            order_matched=int(
                bool(
                    refs and response["items"][0].get("turn_order") and inside(refs[0], begin, end)
                )
            ),
            empty=int(not refs),
            unmapped_first=int(bool(refs and refs[0] not in locations)),
        )
    return dict(result)


def study(name, split):
    checks = []
    groups = []
    out = {"paste": Counter(), "paragraphs": Counter()}
    for _, path in pinned(name, split):
        if path.stem in OFF_TOPIC:
            continue
        ref = load(HOME / f"pdfium-{name}" / (path.stem + ".json"))["pages"]
        stream, pairs = reference(name, ref)
        checks.append([path.stem, digest(stream), digest(str(pairs))])
        if not pairs:
            continue
        raw = convert_pdf(path.read_bytes())["pages"]
        row = {"id": path.stem}
        for mode, c in out.items():
            row[mode] = metric(import_doc(raw, mode == "paste"), stream, pairs)
            c.update(row[mode])
        groups.append(row)
    return {
        "files": len(checks),
        "with_pairs": len(groups),
        "signature": digest(str(checks)),
        "code": fingerprint(),
        "metrics": {k: dict(v) for k, v in out.items()},
    }, groups


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--split", choices=["dev", "test"], required=True)
    p.add_argument("--frozen")
    opts = p.parse_args()
    code = fingerprint()
    if not re.fullmatch(r"[\w-]{1,50}", opts.run) or (opts.split == "test" and code != opts.frozen):
        p.error("pin before test")
    dest = OUT / opts.run
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in ["ir", "fed"]:
        r, details = study(name, opts.split)
        if r["code"] != code:
            raise ValueError("code changed")
        write(dest / f"questions-{name}-{opts.split}.json", r)
        write(dest / f"questions-{name}-{opts.split}-individual.json", details)
        print(name, opts.split, r["with_pairs"], r["metrics"], flush=True)
