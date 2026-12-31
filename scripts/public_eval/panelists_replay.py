"""Replay first responses through each implementation, retaining omissions and warnings."""

import argparse
from pathlib import Path

from meeting_agent import __version__
from meeting_agent.studio import intelligence
from meeting_agent.studio.gateway import AgentError
from scripts.public_eval.bullet_service import INVALID, actions
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_service import Recorded
from scripts.public_eval.semantic_runner import save

VOTES = PUBLIC / "panelists-votes.json"
RUN = PUBLIC / "panelists-actions.json"


def one(row, mode, system):
    request = row["payload"]
    turns = [dict(id=i, speaker=s, text=t) for i, s, t in request["turns"]]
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
        question=request["question"],
        model="recorded",
        source_revision=doc["source_revision"],
        base_revision=0,
    )
    api = intelligence
    if mode == "extract":
        from meeting_agent.studio import evidence_generation as api
    if mode == "action":
        # No new generation. Use only the previously decoded action field(s).
        row = dict(row, raw=canonical({"items": row["items"]}).decode())
    stub = Recorded(dict(row, permitted_systems=[system]))
    plan = api.prepare(doc, req, stub, "probe")
    try:
        reply = api.generate(stub, doc, req, plan, lambda _: None)
    except AgentError as exc:
        require(stub.calls == 1 and exc.code in INVALID, "unexplained rejection")
        return [exc.code, [1] * len(row["ids"])]
    require(
        reply["requests"] == stub.calls == 1
        and not reply["claim_checks"]["attempts"]
        and not reply["claim_checks"]["failed"]
        and row["items"] is not None,
        "unexpected call",
    )
    return ["ok" if row["items"] else "empty", actions(row["items"], reply)]


def run(folder):
    votes = load(VOTES)
    frozen = load(PUBLIC / "panelists-freeze.json")
    pack = load(folder / "replay.json")
    require(sha(canonical(pack)) == votes["pack"], "material changed")

    def compute(mode):
        system = frozen["prompts"]["slots" if mode == "extract" else "prior"]
        return [one(r, mode, system) for r in pack[mode]]

    old = folder / "long.json"
    if __version__ == "1.56.0":
        save(old, dict(pack=votes["pack"], actions=compute("prior")))
        return
    require(__version__ in ("1.94.0", "1.95.0") and load(old)["pack"] == votes["pack"], "service")
    from scripts.public_eval.panelists_generation import check

    check()
    result = {mode: compute(mode) for mode in pack}
    save(RUN, dict(votes=sha(VOTES.read_bytes()), arms=dict(result, long=load(old)["actions"])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    run(parser.parse_args().folder)
