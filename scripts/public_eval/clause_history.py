"""Join previously released, immutable rating ledgers to the matching first replies.

All five studies are now development and regression material. Never assign a
label to a response excluded by its original protocol or expand its denominator.
"""

import json
from collections import Counter
from dataclasses import dataclass

from scripts.public_eval import (
    bullet_report,
    bullet_wire,
    cross_report,
    exchange_report,
    link_ledger,
    owner_report,
    witness_ledger,
)
from scripts.public_eval.enterprise_archive import PUBLIC, ROOT, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.witness_service import path as historical

PAST = ("first", "second", "third", "fourth", "fifth")
FILES = (
    "exchange-v1/test",
    "cross-v1/cross",
    "owner-v1/cross",
    "link-v1/cross",
    "witness-v1/cross",
)


@dataclass(frozen=True)
class Request:
    index: int
    panel: str
    key: str
    row: dict
    labels: list
    original: list
    previous: list
    status: str

    def description(self):
        return {
            "panel": self.panel,
            "group": self.key,
            "key": self.index,
            "state": self.row["status"],
            "original": self.original,
            "previous": self.previous,
            "observed": [list(v) for v in self.labels],
        }

    def statements(self):
        if not self.labels:
            return
        turns = [dict(id=t, speaker=s, text=v) for t, s, v in self.row["payload"]["turns"]]
        for pos, (item, label) in enumerate(
            zip(json.loads(self.row["raw"])["items"], self.labels, strict=True)
        ):
            yield pos, turns, item["refs"], item["text"], label


def panels():
    first = [r for r in exchange_report.read(exchange_report.verify(), True) if r["arm"] == "prior"]
    for v in first:
        v.update(grade=v["kind"], detail="", other=v["calibration"])
    next_ = cross_report.read(True)
    for v, d in zip(next_, load(PUBLIC / "cross-subtypes.json")["types"], strict=True):
        v["detail"] = d
    for panel in (first, next_, owner_report.data()):
        yield [{"record": v, "statements": [v] if v["state"] == "ok" else []} for v in panel]
    yield bullet_report.verified_pairs(
        link_ledger.data(), load(bullet_wire.READINGS), load(bullet_wire.SECOND)
    )
    yield witness_ledger.labels()[0]


def legacy(arm):
    records = load(historical(arm, "history"))
    fifth = load(historical(arm))["runs"]["daily"]
    records["fifth"] = {"inputs": load(historical(arm))["pack"], "actions": fifth["actions"]}
    return records


def study():
    old = legacy("base")
    last = legacy("release")
    group_ids = {}
    offset = 0
    for label, file, examples in zip(PAST, FILES, panels(), strict=True):
        pack = load(ROOT / "data/local" / (file + "-pack.json"))
        rows = [t for t in pack["rows"] if label != "first" or t["id"].endswith("-prior")]
        expected = sha(canonical(rows if label in PAST[:3] else pack))
        require(
            expected == old[label]["inputs"] == last[label]["inputs"],
            "different original input sequence",
        )
        for example, row, base, curr in zip(
            examples, rows, old[label]["actions"], last[label]["actions"], strict=True
        ):
            prior = example["record"]
            require(row["status"] == prior["state"], "mismatched structure")
            labels = [
                (x["grade"], x.get("detail", ""), x.get("basis", ""), x["other"])
                for x in example["statements"]
            ]
            if label in PAST[:3]:
                status = "ok" if labels else "excluded"
                before = [base] if labels else []
                after = [curr] if labels else []
            else:
                status, after = curr
                require(status == base[0], "different historical number validation")
                before = base[1]
            require(len(labels) == len(after) == len(before), "missing item")
            if labels:
                for t, item in zip(
                    example["statements"], json.loads(row["raw"])["items"], strict=True
                ):
                    require(
                        sorted(t["refs"]) == sorted(int(x[1:]) for x in item["refs"]),
                        "unpaired evidence",
                    )
            group = group_ids.setdefault((label, prior["key"]), len(group_ids) + 1)
            yield Request(offset, label, str(group), row, labels, before, after, status)
            offset += 1
    require(offset == 1340, "wrong historical requests")


if __name__ == "__main__":
    rows = list(study())
    print(len(rows), len(set(v.key for v in rows)), sha(canonical([v.description() for v in rows])))
    print(Counter((r.panel, a[0]) for r in rows for a in r.labels))
