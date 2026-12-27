"""No model access. Scan only local masking transformations, not private logs or cloud requests."""

import argparse
import hashlib
import json
import re
import unicodedata
from collections import Counter
from contextlib import ExitStack
from unittest.mock import patch

from meeting_agent.studio.exports import Export, export_document
from meeting_agent.studio.masking import DisclosureMask
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document
from scripts.public_eval.heading_archive import DEST, LABEL, REV, sources


def fold(value):
    return unicodedata.normalize("NFKC", value).casefold()


def legacy(text):
    source, parts = normalize(
        Intake(parts=[{"name": "sample.md", "format": "text", "content": text}])
    )
    return document({**source.model_dump(), "source_revision": "1" * 64}, parts, [])


def assess(text):
    doc = legacy(text)
    rows = doc["turns"]
    expected = {t["id"]: m[1].strip() for t in rows if (m := LABEL.fullmatch(t["quote"]))}
    names = {fold(v) for v in expected.values() if len(v.strip()) >= 2}
    if len(expected) != sum(bool(LABEL.fullmatch(v)) for v in text.splitlines()):
        raise ValueError("ambiguous heading mapping")
    guard = DisclosureMask(rows, "", "", [])
    preview = list(guard.rows(rows))
    seen = {t["id"]: t["text"] for t in preview}
    stats = Counter(
        files=1,
        headers=len(expected),
        distinct=len(set(expected.values())),
        long_names=len(names),
        short_headers=sum(len(v) == 1 for v in expected.values()),
        header_labels_visible=sum(fold(v) in fold(seen[key]) for key, v in expected.items()),
        body_lines=sum(t["id"] not in expected for t in rows),
        body_edited=sum(t["id"] not in expected and seen[t["id"]] != t["text"] for t in rows),
    )
    for fmt in ("preview", "text", "markdown", "json"):
        if fmt == "preview":
            value = "\n".join((t["speaker"] or "") + "\n" + t["text"] for t in preview)
        else:
            opts = Export(
                source_revision=doc["source_revision"],
                base_revision=0,
                format=fmt,
                mask_sensitive=True,
                include_evidence=True,
                include_chapters=True,
            )
            value = export_document(doc, None, [], opts)["content"]
            if fmt == "markdown":
                value = re.sub(r"\\([_#\[*|])", r"\1", value)
            elif fmt == "json":
                value = "\n".join(
                    (t["speaker"] or "") + "\n" + t["text"] for t in json.loads(value)["turns"]
                )
        output = fold(value)
        count = sum(1 for name in names if name in output)
        stats[fmt + "_visible"] = count
        stats[fmt + "_files"] = int(bool(count))
    return stats


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=("initial", "literal", "final"))
    p.add_argument("--split", choices=["dev", "review", "all"], default="all")
    args = p.parse_args()
    with ExitStack() as trial:
        if args.stage == "literal":
            # Apply every colon label throughout the document, including
            # common one-character tokens. Do not enable the loose-title rule.
            trial.enter_context(
                patch("meeting_agent.studio.masking.repeat_label", lambda name: True)
            )
            trial.enter_context(patch("meeting_agent.studio.masking.extra_titles", lambda rows: ()))
        run(args)


def run(args):
    DEST.mkdir(parents=True, exist_ok=True)
    data = {}
    counts = Counter()
    for split, oid, body in sources(counts):
        if args.split not in ("all", split):
            continue
        metrics, inputs = data.setdefault(split, (Counter(), hashlib.sha256()))
        metrics.update(assess(body))
        inputs.update(oid.encode())
        if metrics["files"] % 50 == 0:
            print(
                split,
                metrics["files"],
                metrics["header_labels_visible"],
                metrics["preview_visible"],
                flush=True,
            )
    for split, (metrics, inputs) in data.items():
        result = {
            "source": REV,
            "inputs": inputs.hexdigest(),
            "selection": dict(counts),
            "stats": dict(metrics),
        }
        path = DEST / f"mask-{args.stage}-{split}.json"
        text = json.dumps(result, sort_keys=True, indent=2) + "\n"
        if args.stage == "initial" and path.exists() and path.read_text() != text:
            raise ValueError("prior input differed")
        path.write_text(text)
        print(split, metrics, flush=True)


if __name__ == "__main__":
    main()
