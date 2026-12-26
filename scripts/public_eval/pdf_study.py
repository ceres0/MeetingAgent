"""PDFium line anchors vs naive paste and the actual local PDF conversion pipeline."""

import argparse
import json
import re
import unicodedata
from collections import Counter, defaultdict

from meeting_agent.studio.pdf_import import PdfError, convert_pdf
from meeting_agent.studio.sources import Intake, SourceError, normalize
from meeting_agent.studio.transcript import document
from scripts.public_eval.field_archive import HOME, OUT, pinned
from scripts.public_eval.score import fingerprint
from scripts.public_eval.sources import digest
from scripts.public_eval.summarize import load, write


def letters(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def label(name, line):
    if name == "ir":
        return "reply" if re.match(r"^(?:答|回答|答复|回复|公司回复)\s*[:：]", line) else None
    m = re.match(r"^([A-Z][A-Z'’.-]{1,24}(?:\s+[A-Z][A-Z'’.-]{0,24}){1,4})\.(?:\s|$)", line)
    return letters(m[1]) if m else None


def role(name, value):
    return (
        "reply"
        if name == "ir" and value in {"答", "答复", "回复", "公司回复", "回答"}
        else letters(value or "")
    )


def content(name, page):
    rows = []
    for line in page.splitlines():
        line = line.strip()
        if not line:
            continue
        if name == "fed" and (
            re.fullmatch(r"Page\s*\d+\s*of\s*\d+", line, re.I)
            or re.search(r"Press Conference(?: Call)?\s+(?:FINAL|PRELIMINARY)\b", line, re.I)
        ):
            continue
        if name == "ir" and re.fullmatch(
            r".{0,54}投资者关系活动记录表(?:[（(][\d-]+[）)])?|第\s*\d+\s*页(?:共\s*\d+\s*页)?|投资者关系活动主|要内容介绍|证券代码.{0,45}证券简称.{0,24}",
            line,
        ):
            continue
        rows.append(line)
    return rows


def anchors(name, reference):
    direct = Counter()
    follow = []
    last = None
    for page, raw in enumerate(reference, 1):
        for line in content(name, raw):
            speaker = label(name, line)
            if speaker:
                direct[page, speaker] += 1
            elif last:
                previous, who = last
                # Only the immediate next typographical line after a
                # nonterminal, explicit heading is used as a continuation.
                token = letters(line)[:14]
                if len(token) >= 8 and not re.match(r"^(?:\d+[.、]|问题|问\s*\d*[:：])", line):
                    follow.append((page, who, token, previous != page))
            last = (page, speaker) if speaker and not re.search(r"[。！？!?.]$", line) else None
    return direct, follow


def collect(name, reference, pages, *, layout):
    if layout == "paste":
        pos = 0
        mapping = []
        for i, page in enumerate(pages, 1):
            mapping.append({"page": i, "start": pos, "end": pos + len(page)})
            pos += len(page) + 1
        source = {"format": "text", "content": "\n".join(pages)}
    else:
        source = {
            "format": "pdf_text",
            "content": json.dumps(
                {"pages": pages, "layout": layout}, ensure_ascii=False, separators=(",", ":")
            ),
        }
    m, parts = normalize(Intake(parts=[source]))
    doc = document(m.model_dump(mode="json"), parts, [])
    if any(m.transcript[t["char_start"] : t["char_end"]] != t["quote"] for t in doc["turns"]):
        raise ValueError("source offset drift")
    if layout != "paste":
        mapping = parts[0]["pages"]
        for t in doc["turns"]:
            which = [
                p["page"]
                for p in mapping
                if p["start"] < t["char_end"] and p["end"] > t["char_start"]
            ]
            if not which or t["page"] != min(which) or t["last_page"] != max(which):
                raise ValueError("page mapping drift")
    result = Counter(
        accepted=1,
        possible_document=int(parts[0].get("possible_document", False)),
        turns=len(doc["turns"]),
        page_match=int(len(reference) == len(mapping)),
        pages=len(mapping),
        removed=parts[0].get("removed_lines", 0),
        uncertain=len(parts[0].get("uncertain_pages", [])),
    )
    direct, follow = anchors(name, reference)
    actual = Counter()
    bodies = defaultdict(list)
    for page in mapping:
        number = page["page"]
        expected = (
            letters("".join(content(name, reference[number - 1])))
            if number <= len(reference)
            else ""
        )
        observed = letters(m.transcript[page["start"] : page["end"]])
        if len(expected) >= 5:

            def to_grams(t):
                return Counter(t[i : i + 5] for i in range(len(t) - 4))

            a, b = to_grams(expected), to_grams(observed)
            result.update(grams=sum(a.values()), retained=sum((a & b).values()))
        for item in m.segments:
            a = max(item.char_start, page["start"])
            b = min(item.char_end, page["end"])
            if a >= b:
                continue
            speaker = role(name, item.speaker)
            text = m.transcript[a:b]
            if speaker:
                bodies[number, speaker].append(letters(text))
            if a == item.char_start and label(name, text) == speaker:
                actual[number, speaker] += 1
    result.update(
        headers=sum(direct.values()),
        attributed=sum((direct & actual).values()),
        extra_labels=sum((actual - direct).values()),
    )
    for number, speaker, token, cross in follow:
        matched = int(any(token in row for row in bodies[number, speaker]))
        result.update(continuations=1, linked=matched)
        if cross:
            result.update(breaks=1, across=matched)
    if name == "fed":
        previous = None
        active = None
        for page, raw in enumerate(reference, 1):
            rows = content(name, raw)
            if (
                rows
                and active
                and previous
                and not label(name, rows[0])
                and not re.search(r"[。！？!?.]$", previous)
            ):
                token = letters(rows[0])[:14]
                if len(token) >= 8:
                    hit = any(token in text for text in bodies[page, active])
                    result.update(page_carry=1, carry_linked=int(hit))
            for row in rows:
                active = label(name, row) or active
            previous = rows[-1] if rows else None
    return {
        **result,
        "cross_page_turns": sum(t.get("last_page") != t.get("page") for t in doc["turns"]),
    }


# Data review found an annual report and two policy records in search
# snippets. Preserve these as intake controls, not meeting observations.
OFF_TOPIC = {"1222979774": "annual_report", "1224695391": "policy_update", "1225231378": "policy"}


def run(name, split):
    controls = []
    samples = []
    failures = []
    signals = []
    totals = defaultdict(Counter)
    for _, path in pinned(name, split):
        ref = load(HOME / f"pdfium-{name}" / (path.stem + ".json"))["pages"]
        signals.append([path.stem, len(ref), digest(str(ref))])
        sample = {"id": path.stem}
        if name == "ir" and path.stem in OFF_TOPIC:
            try:
                info = convert_pdf(path.read_bytes())
                status = (
                    "warning"
                    if collect(name, ref, info["pages"], layout="paragraphs")["possible_document"]
                    else "unflagged"
                )
            except (PdfError, SourceError) as e:
                status = e.code
            controls.append(
                {
                    "id": path.stem,
                    "category": OFF_TOPIC[path.stem],
                    "pages": len(ref),
                    "status": status,
                }
            )
            continue
        try:
            packet = convert_pdf(path.read_bytes())
            if len(packet["pages"]) != len(ref):
                failures.append([path.stem, "conversion", "page_count"])
        except PdfError as exc:
            failures.append([path.stem, "conversion", exc.code])
            continue
        for mode in ("paste", "paragraphs", "lines"):
            try:
                sample[mode] = collect(name, ref, packet["pages"], layout=mode)
            except SourceError as exc:
                failures.append([path.stem, mode, exc.code])
                continue
            totals[mode].update(sample[mode])
        samples.append(sample)
    return {
        "code": fingerprint(),
        "signature": digest(str(signals)),
        "files": len(signals) - len(controls),
        "controls": controls,
        "pages": sum(s[1] for s in signals) - sum(v["pages"] for v in controls),
        "failures": failures,
        "totals": {k: dict(v) for k, v in totals.items()},
    }, samples


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--splits", choices=["dev", "test"], nargs="+", default=["dev"])
    p.add_argument("--frozen")
    args = p.parse_args()
    initial = fingerprint()
    if not re.fullmatch(r"[\w-]{1,50}", args.run) or (
        "test" in args.splits and args.frozen != initial
    ):
        p.error("freeze candidate")
    dest = OUT / args.run
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    for split in args.splits:
        for name in ["ir", "fed"]:
            result, details = run(name, split)
            if result["code"] != initial:
                raise ValueError("source code changed")
            write(dest / f"{name}-{split}.json", result)
            write(dest / f"{name}-{split}-individual.json", details)
            print(
                name,
                split,
                result["files"],
                result["pages"],
                result["failures"][:4],
                result["totals"].get("paragraphs"),
                flush=True,
            )
