"""Check known URL residues without retaining any URL, name or source text in the report."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from meeting_agent import __version__
from meeting_agent.studio.exports import Export, export_document
from meeting_agent.studio.masking import DisclosureMask
from meeting_agent.studio.minutes import local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document
from scripts.public_eval.collect import sha
from scripts.public_eval.community_archive import MANIFEST, PUBLIC, ROOT, entries

REPORT = PUBLIC / "link-review.json"


def measure():
    stats = Counter()

    for item in entries():
        if item.collection or item.sidecar or not item.size:
            continue
        text = item.text()
        m, p = normalize(Intake(parts=[{"name": Path(item.path).name, "content": text}]))
        d = document({**m.model_dump(mode="json"), "source_revision": "a" * 64}, p, [])
        guard = DisclosureMask(d["turns"], "", "", [])
        masked = list(guard.rows(d["turns"]))
        sites = [i for i, r in enumerate(d["turns"]) if re.search(r"(?i)https?://", r["quote"])]
        partial = sum(
            bool(re.search(r"//[\w.-]+\.[a-z]{2,}", masked[i]["text"], re.I)) for i in sites
        )
        false_speaker = sum(bool(re.search(r"(?i)https?$", r["speaker"] or "")) for r in d["turns"])
        tags = len(
            [
                row
                for row in local_minutes(d)["decisions"]
                if re.fullmatch(r"[\s_*#]*结论[：:][\s_*]*", row["text"])
            ]
        )
        stats.update(
            files=1,
            rows_with_links=len(sites),
            residual=partial,
            files_with_residual=int(bool(partial)),
            proto_speaker=false_speaker,
            empty_decisions=tags,
        )
        for fmt in ("markdown", "text", "json"):
            opts = dict(
                source_revision=d["source_revision"],
                base_revision=0,
                format=fmt,
                mask_sensitive=True,
                include_evidence=True,
                include_chapters=True,
            )
            if "include_agenda" in Export.model_fields:
                opts.update(include_agenda=True)
            rendered = export_document(d, None, [], Export(**opts))["content"]
            names = set(re.findall(r"(?i)https?://([a-z0-9.-]+\.[a-z]{2,})", text))
            left = sum(host in rendered for host in names)
            raw = len(re.findall(r"(?i)(?:https?:)?//[a-z0-9.-]+\.[a-z]{2,}", rendered))
            stats.update({fmt + "_hosts": left, fmt + "_uri": raw})

    return dict(stats)


def validate(r):
    old = r["before"]
    new = r["after"]
    if (
        r["source"] != sha(MANIFEST)
        or set(old) != set(new)
        or old["files"] != 649
        or new["files"] != 649
        or old["rows_with_links"] != new["rows_with_links"]
        or old["residual"] != 9
        or old["text_hosts"] != 10
        or any(n for k, n in new.items() if k not in ("files", "rows_with_links"))
    ):
        raise ValueError("changed link masking control")
    print(json.dumps(r))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    for op in ["before", "write", "replay"]:
        g.add_argument("--" + op, action="store_true")
    args = p.parse_args()
    initial = ROOT / "links-1.23.0.json"
    if args.before:
        if __version__ != "1.23.0":
            raise ValueError("use the previous fixed checkout for the baseline")
        with initial.open("x") as target:
            json.dump(measure(), target)
    elif args.write:
        data = {
            "source": sha(MANIFEST),
            "before": json.loads(initial.read_text()),
            "after": measure(),
        }
        validate(data)
        with REPORT.open("x") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
    else:
        data = json.loads(REPORT.read_text())
        validate(data)
        if args.replay and measure() != data["after"]:
            raise ValueError("result drift")
