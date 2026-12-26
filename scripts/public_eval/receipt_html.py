"""Verify source offsets and receipt separation on whole public HTML files."""

import argparse
import re
from collections import Counter

from meeting_agent.studio.sources import Intake, SourceError, normalize
from meeting_agent.studio.transcript import document
from scripts.public_eval.field_archive import OUT, pinned
from scripts.public_eval.receipt_study import grade, read, reference
from scripts.public_eval.score import fingerprint, minutes
from scripts.public_eval.sources import digest
from scripts.public_eval.summarize import write


def replay(team):
    counts = Counter()
    scores = Counter()
    files = []
    for manifest, path in pinned(team):
        raw = path.read_text(encoding="utf-8")
        labels = read(path)
        packet = Intake(parts=[{"format": "html", "name": path.name, "content": raw}])
        try:
            source, parts = normalize(packet)
        except SourceError as e:
            if labels or e.code != "no_speech":
                raise
            counts["empty"] += 1
            continue
        expected = [(speaker, line) for _, speaker, line in labels]
        observed = [
            (s.speaker, source.transcript[s.char_start : s.char_end]) for s in source.segments
        ]
        if observed != expected:
            raise ValueError("speaker/text drift: " + path.name)
        doc = document(source.model_dump(mode="json"), parts, [])
        offsets = {segment.char_start: i for i, segment in enumerate(source.segments)}
        mapped = {}
        for t in doc["turns"]:
            if t["char_start"] in offsets:
                current = offsets[t["char_start"]]
            if source.transcript[t["char_start"] : t["char_end"]] != t["quote"]:
                raise ValueError("quote drift")
            mapped[t["id"]] = current
        measured = grade(
            doc, mapped, [t[0] for t in labels], list(range(len(labels))), list(reference(labels))
        )
        files.append([manifest["sha256"], digest(str(observed))])
        counts.update(documents=1, paragraphs=len(labels), dated=int(bool(source.meeting_date)))
        if path.stem.startswith("2021-06-30-apa"):
            actions = minutes.local_minutes(doc)["actions"]
            counts.update(
                retry_markers=measured["marked"],
                retry_actions=len(actions),
                retry_traces=sum(
                    len(a.get("source_record", {}).get("retry_refs", [])) // 2 for a in actions
                ),
            )
        else:
            scores.update(measured)
    return {"signature": digest(str(files)), "counts": dict(counts), "results": dict(scores)}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--frozen", required=True)
    opts = p.parse_args()
    if not re.fullmatch(r"[\w-]{1,50}", opts.run) or opts.frozen != fingerprint():
        p.error("pin implementation")
    dest = OUT / opts.run
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    result = {"code": opts.frozen}
    for team in ["i18n", "apa"]:
        result[team] = replay(team)
        print(team, result[team], flush=True)
    if fingerprint() != opts.frozen:
        raise ValueError("product changed during scoring")
    write(dest / "html.json", result)
