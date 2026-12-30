"""Compare original and voluntarily expanded citations on the released application.

The added turn is a hypothetical user choice. No new labels, automatic
corrections or generated answers can result from this diagnostic.
"""

import argparse
from collections import Counter

from meeting_agent.studio.exchange_review import SentenceRequest, review_sentence
from scripts.public_eval import (
    briefings_ledger as decisions,
)
from scripts.public_eval import (
    briefings_reconstruction as sources,
)
from scripts.public_eval import (
    briefings_report as summary,
)
from scripts.public_eval import roundtables_lookup as lookup
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

PLAN = PUBLIC / "briefings-reference-plan.md"
OUT = PUBLIC / "briefings-lookup.json"
STATES = ("check", "notice", "uncertain", "unconfirmed")


def review(item, added):
    ref_ids = item["refs"]
    revision = "1" * 64
    doc = dict(
        revision=0,
        source_revision=revision,
        content_revision=0,
        turns=[
            dict(id=f"t{n}", part=0, speaker=s, text=t) for n, (s, t) in enumerate(item["turns"], 1)
        ],
    )

    def inspect(which, strict):
        data = review_sentence(
            doc,
            SentenceRequest(
                base_revision=0,
                source_revision=revision,
                refs=[f"t{i}" for i in which],
                text=item["claim"],
                strict_evidence=strict,
            ),
        )
        require(
            data["read_only"] and data["requests"] == 0 and data["strict_evidence"] == strict,
            "unexpected model or write",
        )
        return data["state"]

    return [
        [inspect(ref_ids, strict), inspect([*ref_ids, added], strict)] for strict in [False, True]
    ]


def counts(slots, groups, locations, rows):
    # The earlier reporting helper called the visibility column previous.
    # Supply the actual shipped decision explicitly for this new cohort.
    index = {i: r | {"previous": r["delivery"]} for i, r in slots.items()}

    def assess(v):
        return lookup.assess(index, groups, [z[v] for z in locations])

    literal, context = assess(0), assess(1)
    positions = {
        slot: v for (_, slot), v in zip(groups["positions"], groups["readings"], strict=True)
    }
    transitions = Counter()
    for i, (location, states) in enumerate(zip(locations, rows, strict=True), 1):
        ref = index[i]["refs"]
        options = location[1][1]
        visible = index[i]["delivery"] == "pass"
        require(
            (states is not None) == (visible and bool(options) and len(ref) < 5),
            "changed inclusion",
        )
        if not visible:
            continue
        group = sources.classify(positions[i], ref)
        if options and len(ref) >= 5:
            transitions[group + "_full"] += 1
        if not states:
            continue
        transitions[group + "_compared"] += 1
        if group == "missing":
            transitions["missing_proof_complete"] += lookup.quality(positions[i], ref, options[:1])
        require(len(states) == 2, "missing strict review")
        for mode, (before, after) in zip(("daily", "strict"), states, strict=True):
            require(before in STATES and after in STATES, "unknown status")
            transitions[mode + "_" + group + "_" + before + "_" + after] += 1
            transitions[mode + "_different"] += before != after
            transitions[mode + "_new_unconfirmed_without_support"] += (
                group == "unsupported" and after == "unconfirmed" and before != "unconfirmed"
            )
    return dict(literal=literal, context=context, changes=transitions)


def build(capture):
    selected = load(summary.DELIVERY)["selected"]
    slots = decisions.load_results(selected)[1]
    form = load(sources.FORM)
    if capture:
        locations = lookup.capture(sources, slots)
        examples = sources.wire.restore()[: len(slots)]
        rows = [
            review(item, ids[0])
            if ids and len(item["refs"]) < 5 and slots[i]["delivery"] == "pass"
            else None
            for i, (item, (_, (total, ids))) in enumerate(zip(examples, locations, strict=True), 1)
        ]
    else:
        stored = load(OUT)
        rows, locations = stored["transitions"], stored["locations"]
    require(len(slots) == len(rows) == len(locations), "changed population")
    return dict(
        evidence=sha(sources.FORM.read_bytes()),
        delivery=sha(summary.DELIVERY.read_bytes()),
        plan=sha(PLAN.read_bytes()),
        locator=sha(lookup.FEATURE.read_bytes()),
        adapter=sha(lookup.RUN.read_bytes()),
        locations=locations,
        transitions=rows,
        results=counts(slots, form, locations, rows),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    options = p.parse_args()
    table = build(options.capture)
    if options.capture:
        save(OUT, table)
    require(load(OUT) == table, "different citation results")
    print(table["results"])
