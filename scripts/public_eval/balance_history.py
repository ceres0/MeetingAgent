"""The earlier seven studies are closed. Their ballots can now inform development."""

import json
from collections import Counter
from functools import lru_cache

from scripts.public_eval import anchor_history as prior
from scripts.public_eval import anchor_ledger, anchor_report, anchor_wire
from scripts.public_eval.enterprise_archive import canonical, load, sha
from scripts.public_eval.enterprise_verify import require

PAST = prior.PAST + ("seventh",)


def seventh():
    report = load(anchor_report.OUT)
    require(report["selected"] == "previous", "prior release changed")
    replies = anchor_ledger.load_results("previous")[0]
    batch = load(anchor_wire.PACK)
    require(sha(canonical(batch)) == load(anchor_wire.GRADE)["pack"], "changed answer material")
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
        yield prior.clause_history.Request(
            1598 + i,
            "seventh",
            str(682 + group["cluster"]),
            record,
            tags,
            [prior.action(v, "old") for v in items],
            [prior.action(v, "delivery") for v in items],
            reply["delivery"],
        )


@lru_cache(maxsize=1)
def study():
    old = list(prior.study())
    require(
        len({r.key for r in old}) == 682 and max(int(r.key) for r in old) == 682, "group change"
    )
    batch = old + list(seventh())
    require(
        len(batch) == 2022
        and all(i == r.index for i, r in enumerate(batch))
        and sum(len(r.labels) for r in batch) == 2536
        and len({r.key for r in batch}) == 879,
        "different historical cohort",
    )
    return tuple(batch)


if __name__ == "__main__":
    records = study()
    print(len(records), sha(canonical([r.description() for r in records])))
    print(Counter(c[0] for r in records for c in r.labels))
