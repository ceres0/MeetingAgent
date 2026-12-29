"""Replay each whole original answer, including multi-item outputs and parse failures."""

import json
from collections import Counter

from meeting_agent import __version__
from meeting_agent.studio import intelligence
from meeting_agent.studio.gateway import AgentError
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_service import Recorded
from scripts.public_eval.owner_service import PROMPT
from scripts.public_eval.semantic_runner import save

HOME = PUBLIC.parents[2] / "data/local/link-v1"
VERSIONS = {"1.56.0": "base", "1.62.0": "current", "1.63.0": "candidate", "1.64.0": "release"}
# These are product error codes; never copy free-form error messages into the ledger.
INVALID = (
    "invalid_response",
    "invalid_citation",
    "unverified_number",
    "unverified_quantity",
    "unverified_date",
    "unverified_relation",
    "other",
)


def signature(row):
    return (row["text"], tuple(row["refs"]))


def actions(sent, reply):
    visible = reply["items"]
    before = Counter(map(signature, sent))
    after = Counter(map(signature, visible))
    require(
        not after.keys() - before.keys() and all(before[k] == after[k] for k in after),
        "added content or mixed treatment of duplicates",
    )
    require(
        [signature(r) for r in sent if signature(r) in after] == list(map(signature, visible)),
        "different output order",
    )
    require(
        len(sent) == len(visible) + len(reply.get("withheld", []))
        and reply["total"] == len(visible),
        "unexplained loss",
    )
    notices = set()
    for note in reply.get("claim_advice", []):
        place = note["position"]
        require(
            note["section"] == "items"
            and type(place) is int
            and 1 <= place <= len(visible)
            and note["refs"] == visible[place - 1]["refs"],
            "warning attached to another statement",
        )
        notices.add(place)
    index = 0
    sequence = []
    for row in sent:
        if signature(row) not in after:
            sequence.append(1)
        else:
            index += 1
            sequence.append(2 if index in notices else 0)
    return sequence


def one(item, count, mode="daily"):
    require(mode in {"daily", "balanced", "strict"}, "unregistered mode")
    source = item["payload"]
    gateway = Recorded(item)
    turns = [{"id": t, "text": v, "speaker": s} for t, s, v in source["turns"]]
    doc = dict(
        meeting_id="probe",
        title="单次会议",
        source_revision="0" * 64,
        revision=0,
        content_revision=0,
        meeting_date=None,
        meeting_timezone=None,
        turns=turns,
    )
    req = intelligence.ToolRequest(
        tool="ask",
        question=source["question"],
        model="recorded",
        source_revision=doc["source_revision"],
        base_revision=0,
        mask_sensitive=False,
        strict_evidence=mode == "strict",
        balanced_evidence=mode == "balanced",
    )
    plan = intelligence.prepare(doc, req, gateway, "probe", None)
    status = "ok"
    try:
        reply = intelligence.generate(gateway, doc, req, plan, lambda _: None, None)
    except AgentError as e:
        status = e.code if e.code in INVALID else "other"
        # Whole-response rejection is a loss for every supported item.
        vector = [1] * count
    else:
        require(reply["requests"] == 1 and not reply["claim_checks"]["attempts"], "added call")
        raw = json.loads(item["raw"])
        sent = intelligence._validated(
            raw["items"], intelligence.Statement, {r["id"]: r for r in turns}, 8
        )
        require(
            len(sent) == count and (count > 0 or item["status"] == "empty"),
            "ungraded successful output",
        )
        vector = actions(sent, reply)
    require(gateway.calls == 1 and gateway.prompt == PROMPT, "different prompt or retry")
    return [status, vector]


def main():
    primary = PUBLIC / "bullet-readings.json"
    registry = load(primary)
    batch = load(HOME / "cross-pack.json")
    stamp = sha(canonical(batch))
    require(
        stamp == load(PUBLIC / "link-readings.json")["pack"]
        and sha((PUBLIC / "link-readings.json").read_bytes()) == registry["previous"],
        "not the graded input",
    )
    if __version__ == "1.56.0":
        from scripts.public_eval.link_legacy import original

        original()
    decisions = [one(r, len(q)) for r, q in zip(batch["rows"], registry["requests"], strict=True)]
    side = VERSIONS[__version__]
    save(
        PUBLIC / f"bullet-{side}.json",
        {
            "input": stamp,
            "version": __version__,
            "grades": sha(primary.read_bytes()),
            "entries": decisions,
        },
    )
    print(side, len(decisions), Counter(x[0] for x in decisions))


if __name__ == "__main__":
    main()
