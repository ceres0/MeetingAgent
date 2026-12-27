"""Handmade counterexamples are separate from observed real note markers."""

import argparse
import json
from collections import Counter

from scripts.public_eval.handwritten import DEST, Intake, document, local_minutes, normalize

NEGATIVE = {
    "finished": [
        "Action: done",
        "- AI @alex: send the notes (done)",
        "- AI @alex: send the notes - completed",
        "- TODO: Update rollout [closed]",
        "- AI @alex: send the notes - done",
        "- AI @alex: send the notes ✅",
        "- [x] AI @alex: send the report",
        "* TODO: ~~update the test~~",
    ],
    "missing": [
        "- TODO:",
        "## Action items",
        "- AI @lee:",
        "Action: none",
        "Action: N/A",
        "Action: TBD",
    ],
    "uncertain": [
        "Action: @lee to send the report?",
        "- AI @lee: do not release the notes.",
        "AI: @lee will send the notes to @jo.",
        "- AI @lee: send the report if possible",
        "- AI @lee: check the notes unless cancelled.",
    ],
    "discussion": [
        "AI adoption has increased.",
        "AI tools: what about data?",
        "AI: Can I help?",
        "- AI governance: discuss next time",
        "- AI safety is an open issue.",
    ],
    "tentative_decision": [
        "Decision: TBD",
        "Decision: not approved yet",
        "Decision: should be considered in review",
        "- Decision: we intend to run a pilot",
        "- Decision: still open",
        "- Decision: if possible, add this",
    ],
}
GROUPS = [
    "- AI @team: publish the guide.",
    "AI: @first will send the notes to @second.",
    "- TODO @here: review the data.",
    "- AI @all: test the build.",
    "- AI @lee & @jo: arrange a review.",
    "- AI @channel: submit the form.",
    "Action: @alex to send the report to @dev",
]
POSITIVE = [
    "Action: @jules to send a report",
    "- AI @mo: publish the minutes.",
    "- TODO @alex: share the release plan.",
    "Action: Alex to send the report.",
    "Action: sam: update the code.",
    "- AI: @mira to prepare the agenda.",
]


def parse(value):
    m, p = normalize(Intake(parts=[{"format": "text", "content": value}]))
    return local_minutes(document(m.model_dump(mode="json"), p, []))


def measure():
    result = Counter()
    for label, rows in NEGATIVE.items():
        for text in rows:
            n = parse(text)
            result.update(
                {label: 1, label + "_promoted": int(bool(n["decisions"] or n["actions"]))}
            )
    for text in GROUPS:
        n = parse(text)
        result.update(groups=1, group_owner=int(any(v.get("owner") for v in n["actions"])))
    for text in POSITIVE:
        n = parse(text)
        result.update(
            clear=1,
            action=int(bool(n["actions"])),
            owner=int(any(v.get("owner") for v in n["actions"])),
        )
    return dict(result)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label", choices=["baseline", "named", "final"])
    args = p.parse_args()
    data = measure()
    DEST.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (DEST / f"controls-{args.label}.json").open("x") as f:
        json.dump(data, f, indent=2)
    print(data)
