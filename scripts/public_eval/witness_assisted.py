"""Measure an optional read-only batch journey, keeping the original daily decisions intact."""

import argparse
import json
from collections import Counter
from copy import deepcopy

from meeting_agent import __version__
from meeting_agent.studio.exchange_review import SentenceRequest, review_sentence
from scripts.public_eval import witness_ledger as ledger
from scripts.public_eval import witness_wire as wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_wire import Statement, _validated
from scripts.public_eval.semantic_runner import save
from scripts.public_eval.witness_report import DELIVERY, REPORT

TABLE = PUBLIC / "witness-optional.json"
OUT = PUBLIC / "witness-coverage.json"
STATES = {"check": "c", "notice": "n", "unconfirmed": "u", "uncertain": "x"}


def collect():
    require(__version__ == load(DELIVERY)["version"], "use actual release")
    items, _, _, _ = ledger.results(load(REPORT)["release"])
    data = load(wire.HOME / "cross-pack.json")
    require(load(wire.GRADE)["pack"] == sha(canonical(data)), "different requests")
    records = []
    for r, entry in zip(items, data["rows"], strict=True):
        visible = [i for i, row in enumerate(r["statements"]) if row["release"] == "pass"]
        if len(visible) < 2:
            records.append("")
            continue
        turns = [dict(id=i, speaker=s, text=t) for i, s, t in entry["payload"]["turns"]]
        catalog = {t["id"]: t for t in turns}
        doc = dict(turns=turns, revision=0, content_revision=0, source_revision="0" * 64)
        before = deepcopy(doc)
        parts = _validated(json.loads(entry["raw"])["items"], Statement, catalog, 8)
        decisions = ""
        for pos in visible:
            clause = parts[pos]
            refs = clause["refs"]
            if not (
                2 <= len(clause["text"].strip())
                and len(clause["text"]) <= 800
                and 1 <= len(refs) <= 5
                and all(len(catalog[k]["text"]) <= 1000 for k in refs)
            ):
                decisions += "-"
                continue
            req = SentenceRequest(
                **clause,
                source_revision=doc["source_revision"],
                base_revision=0,
                strict_evidence=True,
            )
            response = review_sentence(doc, req)
            require(
                response["strict_evidence"] is True
                and response["read_only"] is True
                and response["requests"] == 0
                and response["content_revision"] == 0
                and set(response["refs"]) == set(refs)
                and doc == before
                and "text" not in response,
                "unsafe review",
            )
            decisions += STATES[response["state"]]
        records.append(decisions)
    save(
        TABLE,
        {
            "delivery": sha(DELIVERY.read_bytes()),
            "plan": sha((PUBLIC / "witness-assisted-plan.md").read_bytes()),
            "records": records,
        },
    )


def tally(rows, codes):
    counts = Counter()
    buckets = {
        t: Counter() for t in ("A", "R", "U", "T", "主体", "C", "暗因", "A_agreed", "R_agreed")
    }
    for request, menu in zip(rows, codes, strict=True):
        visible = [s for s in request["statements"] if s["release"] == "pass"]
        require(
            type(menu) is str
            and set(menu) <= set("cnux-")
            and len(menu) == (len(visible) if len(visible) >= 2 else 0),
            "invalid batch evidence",
        )
        counts["requests"] += 1
        counts["entries"] += bool(menu and menu.strip("-"))
        counts["retained"] += len(visible)
        counts["checked"] += len(menu.replace("-", ""))
        counts["recommend"] += sum(t in "cnx" for t in menu)
        added = set()
        for k, row in enumerate(visible):
            state = menu[k] if menu else "-"
            for group in (
                row["label"],
                row["grade"] if row["grade"] in "TC" else "",
                row["detail"],
                row["label"] + "_agreed" if row["label"] == row["other"] else "",
            ):
                if group not in buckets:
                    continue
                q = buckets[group]
                q["visible"] += 1
                q["checked"] += state != "-"
                q["already_flagged"] += row["release_notice"]
                q["expanded"] += state in "cnx"
                new = not row["release_notice"] and state in "cnx"
                q["new"] += new
                q["no_signal"] += not row["release_notice"] and state not in "cnx"
                if new:
                    added.add(group)
        counts["new_problem_requests"] += "R" in added
        counts["new_supported_only"] += "A" in added and "R" not in added and "U" not in added
    return {"totals": dict(counts), "cuts": {k: dict(v) for k, v in buckets.items()}}


def analyze():
    data = load(TABLE)
    require(
        data["delivery"] == sha(DELIVERY.read_bytes())
        and data["plan"] == sha((PUBLIC / "witness-assisted-plan.md").read_bytes()),
        "changed review",
    )
    replies, _, _, _ = ledger.results(load(REPORT)["release"])
    return tally(replies, data["records"]) | {"input": sha(TABLE.read_bytes()), "model_calls": 0}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    a = p.parse_args()
    if a.capture:
        collect()
    report = analyze()
    if a.capture:
        save(OUT, report)
    require(report == load(OUT), "changed counts")
    print(report)
