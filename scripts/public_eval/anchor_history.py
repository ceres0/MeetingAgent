"""History for the new experiment. Never mix the additional holdout with these requests."""

import json
from collections import Counter
from functools import lru_cache

from scripts.public_eval import clause_history, clause_ledger, clause_report, clause_wire
from scripts.public_eval.enterprise_archive import canonical, load, sha
from scripts.public_eval.enterprise_verify import require

PAST = clause_history.PAST + ("sixth",)


def action(row, stage):
    return 1 if row[stage] == "stop" else (2 if row[stage + "_notice"] else 0)


def sixth():
    report = load(clause_report.OUT)
    require(report["selected"] == "previous", "unknown prior release")
    replies = clause_ledger.load_results("previous")[0]
    batch = load(clause_wire.PACK)
    require(sha(canonical(batch)) == load(clause_wire.GRADE)["pack"], "not the original responses")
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
        yield clause_history.Request(
            1340 + i,
            "sixth",
            str(565 + group["cluster"]),
            record,
            tags,
            [action(v, "old") for v in items],
            [action(v, "delivery") for v in items],
            reply["delivery"],
        )


@lru_cache(maxsize=1)
def study():
    old = list(clause_history.study())
    require(
        len({r.key for r in old}) == 565 and max(int(r.key) for r in old) == 565,
        "historical numbering",
    )
    batch = old + list(sixth())
    require(
        len(batch) == 1598
        and all(i == r.index for i, r in enumerate(batch))
        and sum(len(r.labels) for r in batch) == 1910,
        "unexpected denominator",
    )
    return tuple(batch)


if __name__ == "__main__":
    docs = study()
    print(len(docs), len({r.key for r in docs}), sha(canonical([r.description() for r in docs])))
    print(Counter(r.panel for r in docs))
    print(Counter(t[0] for r in docs for t in r.labels))
