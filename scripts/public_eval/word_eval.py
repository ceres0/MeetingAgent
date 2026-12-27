"""Replay public Word sources through a disposable offline API, comparing body and table locations."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel
from meeting_agent.studio.word_import import MIME
from scripts.public_eval.field_archive import OUT
from scripts.public_eval.word_archive import cached, documents, reference

API = "/v1/studio"
DEST = OUT / "word"


def compact(text):
    return "".join(text.split())


def expected(blocks):
    slots = {}
    for block in blocks:
        if "paragraph" in block:
            if value := compact(block["text"]):
                slots[(block["paragraph"],)] = value
        else:
            for index, text in enumerate(block["cells"], 1):
                if value := compact(text):
                    slots[block["table"], block["row"], index] = value
    return slots


def location(loc):
    if "paragraph" in loc:
        return (loc["paragraph"],)
    return (loc["table"], loc["row"], loc["cell"])


def save(client, name, entry):
    data = cached(entry)
    sources = API + "/imports"
    result = client.post(
        sources + "/word", content=data, headers={"content-type": MIME}
    ).raise_for_status()
    if "no-store" not in result.headers.get("cache-control", ""):
        raise ValueError("conversion is cacheable")
    packet = result.json()
    intake = {
        "title": name,
        "parts": [
            {
                "format": "word_text",
                "name": name + ".docx",
                "content": json.dumps(packet, ensure_ascii=False, separators=(",", ":")),
            }
        ],
    }
    preview = client.post(sources + "/preview", json=intake).raise_for_status().json()
    payload = {**intake, "preview_hash": preview["preview_hash"], "idempotency_key": name}
    saved = client.post(sources, json=payload).raise_for_status().json()
    repeated = client.post(sources, json=payload).raise_for_status().json()
    if repeated["created"] or not saved["created"] or repeated["meeting_id"] != saved["meeting_id"]:
        raise ValueError("inconsistent receipt")
    record = client.get(API + "/meetings/" + saved["meeting_id"]).raise_for_status().json()
    return packet, record


def measure(stats, ref, packet, record):
    gold = expected(ref["blocks"])
    target = expected(packet["blocks"])
    got = {}
    for t in record["turns"]:
        loc = location(t["word"])
        got[loc] = got.get(loc, "") + compact(t["quote"])
    paragraphs = {k: v for k, v in gold.items() if len(k) == 1}
    cells = {k: v for k, v in gold.items() if len(k) == 3}
    rows = {k[:2] for k in cells}
    plain = [compact(s) for s in ref["plain"] if compact(s)]
    if plain != list(paragraphs.values()):
        raise ValueError("reference disagreement")
    stats.update(
        files=1,
        paragraph_slots=len(paragraphs),
        cell_slots=len(cells),
        files_with_tables=int(bool(cells)),
        tables=len({k[0] for k in cells}),
        rows=len(rows),
        row_matches=sum(all(got.get(k) == v for k, v in cells.items() if k[:2] == r) for r in rows),
        reference_chars=sum(map(len, gold.values())),
        plain_chars=sum(map(len, plain)),
        plain_complete=int(list(gold.values()) == plain),
        converted_complete=int(list(gold.items()) == list(target.items())),
        restored_complete=int(list(gold.items()) == list(got.items())),
        restored_slots=sum(got.get(k) == v for k, v in gold.items()),
        restored_chars=sum(len(v) for k, v in gold.items() if got.get(k) == v),
        extra_slots=len(got.keys() - gold.keys()),
        turns=len(record["turns"]),
        automatic_names=sum(t["speaker"] is not None for t in record["turns"]),
        automatic_times=sum(t["start"] is not None for t in record["turns"]),
        short_link=int("short_link" in packet["warnings"]),
        merged=int("merged" in packet["warnings"]),
    )


def test_table(client, ref, record, strict=False, trace=False):
    rows = [r for r in ref["blocks"] if "table" in r]
    if len(rows) != 24 or [s.lower().strip() for s in rows[0]["cells"][1:]] != [
        "question",
        "answer",
    ]:
        raise ValueError("unexpected reference table")
    locations = {t["id"]: location(t["word"]) for t in record["turns"]}
    stats = Counter()
    for r in rows[1:]:
        key = (r["table"], r["row"], 3)
        refs = [t for t, k in locations.items() if k == key]
        q = r["cells"][1].strip()
        result = (
            client.post(
                API + "/meetings/" + record["meeting_id"] + "/ask",
                json={
                    "question": q,
                    "strict": strict,
                    "base_revision": record["revision"],
                    "source_revision": record["source_revision"],
                },
            )
            .raise_for_status()
            .json()
        )
        items = result.get("items", [])
        ranks = [item["refs"][0] for item in items if item.get("refs")]
        first = ranks[0] if ranks else None
        stats.update(
            rows=1,
            no_reference=int(not refs),
            first=int(bool(refs) and first == refs[0]),
            any_first_row=int(first in refs),
            shown=int(bool(refs) and refs[0] in ranks),
            empty=int(not ranks),
            question_instead=int(locations.get(first) == (*key[:2], 2)),
            other_row=int(first is not None and locations[first][:2] != key[:2]),
        )
        if trace:
            print(
                "row",
                r["row"],
                "query chars",
                len(q),
                "answer fragments",
                len(refs),
                "intent",
                result.get("intent"),
                "locations",
                [locations[v][1:] for v in ranks[:3]],
            )
    return dict(stats)


def run(exe, trace):
    series = defaultdict(Counter)
    output = {}
    with TemporaryDirectory() as folder:
        settings = Settings(
            _env_file=None,
            provider="fake",
            api_tokens={},
            data_dir=Path(folder),
            retrieval_mode="bm25",
            jev_mode="off",
        )
        with TestClient(create_app(settings, FakeModel(), offline=True)) as client:
            for entry in list(documents()):
                name = entry["id"]
                group = name.split("-")[0]
                ref = reference(exe, entry)
                packet, record = save(client, name, entry)
                measure(series[group], ref, packet, record)
                if name == "daff-1":
                    output["qa"] = test_table(client, ref, record, trace=trace)
                    output["strict"] = test_table(client, ref, record, strict=True)
            if len(client.get(API + "/library").raise_for_status().json()["meetings"]) != 31:
                raise ValueError("deduplication changed")
    output["groups"] = {k: dict(v) for k, v in series.items()}
    total = Counter()
    for row in series.values():
        total.update(row)
    output["all"] = dict(total)
    return output


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("python", type=Path, help="isolated interpreter with python-docx 1.2.0")
    args.add_argument("--label", choices=["initial", "current"], default="current")
    args.add_argument("--trace", action="store_true", help="print QA locations without text")
    opts = args.parse_args()
    data = run(opts.python, opts.trace)
    DEST.mkdir(parents=True, exist_ok=True)
    path = DEST / (opts.label + ".json")
    value = json.dumps(data, indent=2, sort_keys=True) + "\n"
    if opts.label == "initial" and path.exists() and path.read_text() != value:
        raise SystemExit("keep the initial comparison intact")
    path.write_text(value)
    for k in ("all", "qa", "strict"):
        print(k, data[k])


if __name__ == "__main__":
    main()
