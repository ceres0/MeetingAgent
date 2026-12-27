"""Count answer locations, original structure and removed-answer controls on published documents."""

import argparse
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel
from meeting_agent.studio.chapters import outline, select_section
from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document
from meeting_agent.studio.word_import import MIME
from scripts.public_eval.field_archive import OUT
from scripts.public_eval.forum_archive import BASE, entries
from scripts.public_eval.word_archive import cached, reference
from scripts.public_eval.word_eval import API, compact, expected

DEST = OUT / "forum"


def choose(packet):
    if not packet.get("candidates"):
        return packet
    return {**packet, "selected": [r["prompt"] for r in packet["candidates"]]}


def intake(packet):
    return {
        "title": "local assessment",
        "parts": [
            {
                "name": "forum.docx",
                "format": "word_text",
                "content": json.dumps(packet, ensure_ascii=False, separators=(",", ":")),
            }
        ],
    }


def simulate(packet):
    data, parts = normalize(Intake.model_validate(intake(packet)))
    return document(data.model_dump(), parts, [])


def written(client, raw, case, *, headings_only=False):
    packet = (
        client.post(API + "/imports/word", content=raw, headers={"content-type": MIME})
        .raise_for_status()
        .json()
    )
    if headings_only:
        # Recreate the intermediate input with numbered paragraphs treated as
        # ordinary text. The classifier receives the same headings and wording.
        from meeting_agent.studio.word_sections import suggestions
        from meeting_agent.studio.word_text import WordText

        packet.pop("candidates", None)
        for item in packet["blocks"]:
            if item.get("role") == "list":
                item.pop("role")
        packet["candidates"] = suggestions(WordText.model_validate(packet).blocks)
    body = intake(choose(packet))
    plan = client.post(API + "/imports/preview", json=body).raise_for_status().json()
    result = (
        client.post(
            API + "/imports",
            json={**body, "preview_hash": plan["preview_hash"], "idempotency_key": case},
        )
        .raise_for_status()
        .json()
    )
    saved = client.get(API + "/meetings/" + result["meeting_id"]).raise_for_status().json()
    return packet, saved


def refs(result):
    return [i for r in result["items"] for i in r["refs"]]


def evaluate(client, exe, entry, trace, *, headings_only=False):
    source = cached(entry, base=BASE)
    ref = reference(exe, entry, base=BASE)
    numbers = {p["paragraph"]: p["text"] for p in ref["blocks"] if p.get("text", "").strip()}
    packet, doc = written(client, source, entry["id"], headings_only=headings_only)
    gold = expected(ref["blocks"])
    values = {}
    by_id = {}
    for t in doc["turns"]:
        pos = t["word"]["paragraph"]
        by_id[t["id"]] = pos
        values[pos,] = values.get((pos,), "") + compact(t["quote"])
    wrong = len(set(gold.items()) ^ set(values.items()))
    if trace and wrong:
        print(
            entry["id"],
            "unmatched positions",
            [
                (k, len(v), len(gold.get(k, "")), len(values.get(k, "")))
                for k, v in list(set(gold.items()) ^ set(values.items()))[:3]
            ],
        )
    pairs = {
        by_id[p["prompt_refs"][0]]: [by_id[i] for i in p["refs"]] for p in doc.get("word_pairs", [])
    }
    starts = {a for a, b in entry["spans"]}
    chapters = outline(doc["turns"])
    bounds = {
        t["id"]: c["first"]
        for c in chapters
        for t in doc["turns"]
        if int(c["first"][1:]) <= int(t["id"][1:]) <= int(c["last"][1:])
    }
    stats = Counter(
        questions=len(starts),
        proposed=len(packet.get("candidates", [])),
        paired=len(pairs),
        extra_pairs=len(pairs.keys() - starts),
        words_untouched=int(list(values.items()) == list(gold.items())),
        pending=sum(
            bool(starts & {by_id[i] for i in r["refs"]}) for r in doc["minutes"]["questions"]
        ),
        automatic_speakers=len(doc["speakers"]),
    )
    seen = set()
    for index, (p, last) in enumerate(entry["spans"], 1):
        question = numbers[p].strip()
        expected_answer = [i for i in range(p + 1, last + 1) if i in numbers]
        if "?" not in question or not expected_answer or question in seen:
            raise ValueError("reference changed")
        seen.add(question)
        data = (
            client.post(
                API + "/meetings/" + doc["meeting_id"] + "/ask",
                json={
                    "question": question,
                    "source_revision": doc["source_revision"],
                    "base_revision": 0,
                },
            )
            .raise_for_status()
            .json()
        )
        found = [by_id[i] for i in refs(data)]
        scope_ids = [i for i, x in by_id.items() if p <= x <= last]
        chapter = bounds.get(scope_ids[0])
        excerpt = select_section(doc, chapter, chapters)[0] if chapter else doc
        scoped = [by_id[i] for i in refs(answer(excerpt, question, local_minutes(excerpt)))]
        # Re-run detection on a copy missing this entire reply. Retain later headings.
        altered = {k: v for k, v in packet.items() if k not in ("selected", "candidates")}
        altered["blocks"] = [
            b for b in packet["blocks"] if b.get("paragraph") not in expected_answer
        ]
        if packet.get("candidates"):
            from meeting_agent.studio.word_sections import suggestions
            from meeting_agent.studio.word_text import WordText

            altered["selected"] = [
                v["prompt"] for v in suggestions(WordText.model_validate(altered).blocks)
            ]
        shortened = simulate(altered)
        absent = answer(shortened, question, local_minutes(shortened))
        stats.update(
            first=int(bool(found) and found[0] == expected_answer[0]),
            any_reference=int(bool(set(found) & set(expected_answer))),
            outside=int(bool(set(found) - set(expected_answer))),
            own_question=int(bool(found) and found[0] == p),
            empty=int(not found),
            grouped=int(list(dict.fromkeys(pairs.get(p, []))) == expected_answer),
            split_groups=int(len({bounds.get(i) for i in scope_ids}) > 1),
            scoped_first=int(bool(scoped) and scoped[0] == expected_answer[0]),
            removed_shown=int(bool(absent["items"])),
            removed_paired=int(
                bool(absent["items"]) and absent.get("retrieval") in {"word_section", "word_row"}
            ),
        )
        if trace and (not found or found[0] != expected_answer[0] or absent["items"]):
            print(
                entry["id"],
                index,
                p,
                last,
                "answer",
                found[:2],
                "after omission",
                absent["intent"],
                len(absent["items"]),
            )
    return dict(stats)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("python", type=Path)
    p.add_argument("label", choices=["initial", "trial", "current"])
    p.add_argument("--trace", action="store_true")
    args = p.parse_args()
    with TemporaryDirectory() as temp:
        settings = Settings(
            _env_file=None,
            data_dir=Path(temp),
            provider="fake",
            retrieval_mode="bm25",
            jev_mode="off",
            api_tokens={},
        )
        with TestClient(create_app(settings, FakeModel(), offline=True)) as client:
            results = {}
            for e in entries():
                scores = evaluate(
                    client, args.python, e, args.trace, headings_only=args.label == "trial"
                )
                results[e["kind"]] = scores
                print(e["id"], scores, flush=True)
    DEST.mkdir(parents=True, exist_ok=True)
    f = DEST / (args.label + ".json")
    value = json.dumps(results, indent=2, sort_keys=True) + "\n"
    if f.exists() and args.label == "initial" and f.read_text() != value:
        raise ValueError("baseline changed")
    f.write_text(value)


if __name__ == "__main__":
    main()
