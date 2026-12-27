"""Exact questions and separately constructed partial-quote requests on the same real table."""

import argparse
import json
import re
from collections import Counter, defaultdict
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from meeting_agent.api import create_app
from meeting_agent.config import Settings
from meeting_agent.provider import FakeModel
from scripts.public_eval.word_archive import documents, reference
from scripts.public_eval.word_eval import API, DEST, location, save


def candidates(question):
    words = question.split()
    count = min(len(words), 8)
    offset = (len(words) - count) // 2
    fragment = " ".join(words[offset : offset + count])
    yield "original", question
    yield "partial", f"“{fragment}”的答复是什么？"
    yield "english", f'What was the response to "{fragment}"?'
    yield "unrelated", f'What was the response to "{fragment} 74819526"?'


def evaluate(client, record, ref):
    by_ref = {t["id"]: location(t["word"]) for t in record["turns"]}
    chapters = {
        t["id"]: c["first"]
        for c in record["chapters"]
        for t in record["turns"]
        if int(c["first"][1:]) <= int(t["id"][1:]) <= int(c["last"][1:])
    }
    boundaries = defaultdict(set)
    for tid, pos in by_ref.items():
        boundaries[pos[:2]].add(chapters.get(tid))
    stats = defaultdict(Counter)
    rows = [r for r in ref["blocks"] if r.get("row", 0) > 1]
    if len(rows) != 23:
        raise ValueError("unexpected reference")
    for r in rows:
        desired = (r["table"], r["row"], 3)
        first = next(i for i, v in by_ref.items() if v == desired)
        for name, query in candidates(r["cells"][1].strip()):
            scoped = name == "original"
            for scope in [None, chapters[first]] if scoped else [None]:
                asked = (
                    client.post(
                        API + "/meetings/" + record["meeting_id"] + "/ask",
                        json={
                            "question": query,
                            "source_revision": record["source_revision"],
                            "base_revision": record["revision"],
                            "chapter_start": scope,
                        },
                    )
                    .raise_for_status()
                    .json()
                )
                key = "chapter" if scope else name
                refs = [i for item in asked["items"] for i in item["refs"]]
                stats[key].update(
                    probes=1,
                    first=int(bool(refs) and refs[0] == first),
                    outside_answer=int(any(by_ref[i] != desired for i in refs)),
                    shown=int(bool(refs)),
                    row_rule=int(asked.get("retrieval") == "word_row"),
                    any_outside_scope=int(bool(scope) and any(chapters[i] != scope for i in refs)),
                )
    return {
        "queries": {k: dict(v) for k, v in stats.items()},
        "split_rows": sum(len(s) > 1 for s in boundaries.values()),
        "pending_question_entries": sum(
            any(by_ref[i][-1] == 2 for i in item["refs"]) for item in record["minutes"]["questions"]
        ),
        "paired": len(record.get("word_pairs", [])),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("python", type=Path)
    parser.add_argument("--label", choices=["initial", "paired", "current"], default="current")
    opt = parser.parse_args()
    entry = next(e for e in documents() if e["id"] == "daff-1")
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
            _, record = save(client, "example", entry)
            # Disable just the fragment recognizer to reproduce the intermediate
            # exact-question experiment. Never change an installed service.
            rule = (
                patch("meeting_agent.studio.word_pairs._EXPLICIT", re.compile("(?!)"))
                if opt.label == "paired"
                else nullcontext()
            )
            with rule:
                data = evaluate(client, record, reference(opt.python, entry))
    DEST.mkdir(parents=True, exist_ok=True)
    result = DEST / ("qa-" + opt.label + ".json")
    text = json.dumps(data, indent=2, sort_keys=True) + "\n"
    if opt.label != "current" and result.exists() and result.read_text() != text:
        raise SystemExit("prior comparison exists")
    result.write_text(text)
    print(data)


if __name__ == "__main__":
    main()
