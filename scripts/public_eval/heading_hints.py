"""Replay the import hint on other meeting styles. Never call the model or persist any source."""

import json
from collections import Counter

from meeting_agent.studio.markdown_speakers import hint
from scripts.public_eval.brief_issues import files
from scripts.public_eval.community_archive import entries
from scripts.public_eval.heading_archive import DEST, sources
from scripts.public_eval.independent_notes import records


def other():
    seen = set()
    for _, oid, raw in files():
        if oid not in seen:
            yield "scs", raw
        seen.add(oid)
    for name in ("node_tsc", "wasm_notes"):
        for _, body in records(name, Counter()):
            yield name, body
    for item in entries():
        if not (item.collection or item.sidecar or not item.size):
            yield "technical", item.text()


def main():
    counts = Counter()
    for split, _, text in sources(Counter()):
        counts[split] += 1
        counts[split + "_hint"] += int(hint(text) is not None)
    for key, body in other():
        counts[key] += 1
        counts[key + "_hint"] += int(hint(body) is not None)
    DEST.mkdir(parents=True, exist_ok=True)
    (DEST / "heading-hints.json").write_text(json.dumps(counts, sort_keys=True, indent=2) + "\n")
    print(counts)


if __name__ == "__main__":
    main()
