"""The earlier seventeen studies are closed. Their ballots can now inform development."""

import json
from collections import Counter
from functools import lru_cache

from scripts.public_eval import roundtables_history as prior
from scripts.public_eval import roundtables_ledger, roundtables_report, roundtables_wire
from scripts.public_eval.anchor_history import action
from scripts.public_eval.clause_history import Request
from scripts.public_eval.enterprise_archive import canonical, load, sha
from scripts.public_eval.enterprise_verify import require

PAST = prior.PAST + ("seventeenth",)


def seventeenth():
    report = load(roundtables_report.OUT)
    require(report["selected"] == "previous", "prior release changed")
    replies = roundtables_ledger.load_results("previous")[0]
    batch = load(roundtables_wire.PACK)
    require(
        sha(canonical(batch)) == load(roundtables_wire.GRADE)["pack"], "changed answer material"
    )
    for i, (reply, record) in enumerate(zip(replies, batch["rows"], strict=True)):
        group = reply["record"]
        items = reply["statements"]
        tags = []
        if items:
            statements = json.loads(record["raw"])["items"]
            for v, raw in zip(items, statements, strict=True):
                require(
                    sorted("t" + str(k) for k in v["refs"]) == sorted(raw["refs"]),
                    "different citations",
                )
                tags.append((v["grade"], v["detail"], v["basis"], v["other"]))
        yield Request(
            3494 + i,
            "seventeenth",
            str(1359 + group["cluster"]),
            record,
            tags,
            [action(v, "old") for v in items],
            [action(v, "delivery") for v in items],
            reply["delivery"],
        )


@lru_cache(maxsize=1)
def study():
    old = list(prior.study())
    require(
        len({r.key for r in old}) == 1359 and max(int(r.key) for r in old) == 1359, "group change"
    )
    batch = old + list(seventeenth())
    require(
        len(batch) == 3538
        and all(i == r.index for i, r in enumerate(batch))
        and sum(len(r.labels) for r in batch) == 4685
        and len({r.key for r in batch}) == 1379,
        "different historical cohort",
    )
    return tuple(batch)


if __name__ == "__main__":
    records = study()
    print(len(records), sha(canonical([r.description() for r in records])))
    print(Counter(c[0] for r in records for c in r.labels))
