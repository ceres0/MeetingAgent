"""Sensitivity checks after the primary protocol. Never choose a different arm here."""

import argparse
import json
from collections import Counter

from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.panelists_cards import bundle, trial
from scripts.public_eval.panelists_replay import RUN, VOTES
from scripts.public_eval.panelists_report import OUT, request, totals
from scripts.public_eval.panelists_votes import VALID, agreement, band, label
from scripts.public_eval.semantic_runner import save

AUDIT = PUBLIC / "panelists-audit.json"
SUMMARY = PUBLIC / "panelists-sensitivity.json"


def independent(votes, arms, extra):
    tags = extra["readings"]
    require(
        extra["votes"] == sha(VOTES.read_bytes())
        and len(votes["pairs"]) == len(tags)
        and all(VALID.fullmatch(v) and v[1] == "0" for v in tags),
        "independent reading",
    )
    repeated = extra["repeat"]
    require(
        len(repeated) == 19
        and {votes["meetings"][k] for k, _ in repeated} == set(range(19))
        and all(VALID.fullmatch(v) for _, v in repeated),
        "missing repeat",
    )
    table = {}
    for mode, batch in arms.items():
        ids = votes["ids"]["prior" if mode == "long" else mode]
        table[mode] = totals(
            request(keys, entry, tags, votes["lengths"])
            for keys, entry in zip(ids, batch, strict=True)
        )
        del table[mode]["points"]
    pairs = [(label(v), code) for v, code in zip(votes["pairs"], tags, strict=True)]
    return dict(
        table=table,
        repeat=sum(band(tags[k]) == band(v) for k, v in repeated),
        band=agreement([(band(a), band(b)) for a, b in pairs]),
        category=agreement([(a[0], b[0]) for a, b in pairs]),
    )


def diagnose():
    _, pack, _ = bundle()
    result = Counter()
    for row in pack["extract"]:
        cards = json.loads(row["raw"])["items"]
        turns = row["payload"]["turns"]
        for c in cards:
            cited = [(s, t) for ref, s, t in turns if ref in c["refs"]]
            actor = c["actor"]
            result["cards"] += 1
            result["multiple"] += len(cited) > 1
            result["actor_speaker"] += any(actor == s for s, _ in cited)
            result["actor_text"] += bool(actor) and any(actor in t for _, t in cited)
            result["literal_evidence"] += any(c["evidence"] in t for _, t in cited)
        without = dict(items=[dict(c, actor="") for c in cards])
        result["changed_without_actor"] += (
            trial.gen.project(without, turns)["items"] != row["items"]
        )
    return dict(result)


def verify():
    votes, run = load(VOTES), load(RUN)
    return dict(
        primary=sha(OUT.read_bytes()),
        audit=sha(AUDIT.read_bytes()),
        independent=independent(votes, run["arms"], load(AUDIT)),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--local", action="store_true", help="Also read local response traces")
    args = cli.parse_args()
    fields = verify()
    if args.local:
        save(SUMMARY, dict(fields, locator=diagnose()))
    summary = load(SUMMARY)
    require(summary == dict(fields, locator=summary["locator"]), "sensitivity")
    print("independent audit", summary["independent"]["band"], summary["locator"])
