"""Check the new import mode against raw offsets, public label literals and the actual local plan."""

import argparse
import json
import re
from collections import Counter
from types import SimpleNamespace

from meeting_agent.studio.exports import Export, export_document
from meeting_agent.studio.intelligence import ToolRequest, prepare
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document
from scripts.public_eval.heading_archive import DEST, LABEL, sources
from scripts.public_eval.heading_mask import fold

API = SimpleNamespace(available=True, provider="test-only", endpoint="local", models=["test"])


def assess(body, trace):
    m, parts = normalize(
        Intake(parts=[{"format": "speaker_md", "name": "record.md", "content": body}])
    )
    d = document(
        {**m.model_dump(), "source_revision": "0" * 64, "meeting_id": "fixture"}, parts, []
    )
    ids = {p["line"] for p in d["source_context"]}
    if any(t.get("source_line") in ids for t in d["turns"]):
        raise ValueError("context supplied as speech")
    params = {"base_revision": 0, "source_revision": d["source_revision"], "mask_sensitive": True}
    plan = prepare(d, ToolRequest(**params, tool="minutes", model="test"), API, "local")
    visible = plan.preview["disclosure"]["turns"]
    if [r[0] for r in visible] != [t["id"] for t in d["turns"]]:
        raise ValueError("preview selection changed")
    names = {
        fold(x[1].strip())
        for line in body.splitlines()
        if (x := LABEL.fullmatch(line)) and len(x[1].strip()) >= 2
    }
    stats = Counter(files=1, labels=len(names), context=len(ids), shown=len(visible))
    for fmt in ("preview", "text", "json", "markdown"):
        if fmt == "preview":
            output = "\n".join((row[1] or "") + "\n" + row[2] for row in visible)
        else:
            spec = Export(
                **params,
                format=fmt,
                include_evidence=True,
                include_chapters=True,
                include_agenda=True,
                include_word_pairs=True,
            )
            output = export_document(d, None, [], spec)["content"]
            if fmt == "markdown":
                output = re.sub(r"\\([_#\[*|])", r"\1", output)
            if fmt == "json":
                output = "\n".join(
                    (t["speaker"] or "") + "\n" + t["text"] for t in json.loads(output)["turns"]
                )
        out = fold(output)
        hits = [v for v in names if v in out]
        stats[fmt + "_visible"] += len(hits)
        stats[fmt + "_affected"] += int(bool(hits))
        if trace and hits:
            print(fmt, [len(v) for v in hits[:6]], flush=True)
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--trace", action="store_true")
    opts = parser.parse_args()
    totals = {"dev": Counter(), "review": Counter()}
    for split, _, body in sources(Counter()):
        totals[split].update(assess(body, opts.trace))
        if totals[split]["files"] % 50 == 0:
            print(split, totals[split]["files"], totals[split]["preview_visible"], flush=True)
    DEST.mkdir(parents=True, exist_ok=True)
    (DEST / "heading-source-preview.json").write_text(
        json.dumps(totals, sort_keys=True, indent=2) + "\n"
    )
    print(totals)
