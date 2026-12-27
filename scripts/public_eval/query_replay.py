"""Recheck evidence and costs after metadata support. Do not replay or infer model votes."""

import json
from collections import Counter

from meeting_agent.storage import Store
from scripts.public_eval.blind_sources import PUBLIC, load
from scripts.public_eval.tool_frontier import (
    CORPUS,
    SERIES,
    Combined,
    Meter,
    Older,
    Routed,
    Schedule,
    trial,
)
from scripts.public_eval.tool_votes import BANKS
from scripts.public_eval.tool_votes import trial as direction_trial

OUT = PUBLIC / "query-replay.json"


def replay(store, team):
    setup = load(CORPUS / (team + ".json"))
    reference = load(PUBLIC / "tool-value.json")["timeline"][team]["arms"]
    c = Counter()
    for key, strategy in (
        ("combined_1", Combined),
        ("ends_1", Meter),
        ("older_1", Older),
        ("recent_2", Schedule),
        ("adaptive_1", Routed),
        ("adaptive_2", Routed),
    ):
        recorded = load(CORPUS / f"after-{team}-{key}.json")
        if recorded["summary"]["keys"] != reference["after." + key]["keys"]:
            raise ValueError("changed tasks")
        for q in setup["questions"]:
            ident, category, flags, trace, _ = trial(
                store,
                setup,
                q,
                strategy,
                int(key[-1]),
                "timeline" if strategy == Meter else "investigate",
            )
            prev = recorded["rows"][ident]
            if category != prev["category"] or flags != prev["flags"] or trace != prev["trace"]:
                raise ValueError("evidence, budget or sequence changed")
            c["timeline_checks"] += 1
    pairs = load(CORPUS / f"votes-{team}.json")
    topics = [q for q in setup["questions"] if q[2] == "repeat"]
    for row, idx in zip(pairs, range(2 * len(topics)), strict=True):
        i, j = divmod(idx, 2)
        goal = BANKS[team][i % 24][j]
        for arm in ("first", "last", "both", "local", "rule"):
            current = direction_trial(store, setup, topics[i], arm, goal, j, None)
            if any(current[k] != row[arm][k] for k in current if k != "ms"):
                raise ValueError("direction probe changed")
            c["direction_checks"] += 1
    return dict(c)


def main():
    store = Store(CORPUS / "public.sqlite")
    try:
        output = {team: replay(store, team) for team in SERIES}
    finally:
        store.close()
    if OUT.exists() and output != load(OUT):
        raise ValueError("preserve comparison totals")
    OUT.write_text(json.dumps(output, indent=2, sort_keys=True) + "\n")
    print(output)


if __name__ == "__main__":
    main()
