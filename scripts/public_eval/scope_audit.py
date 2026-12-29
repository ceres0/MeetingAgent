"""Post-hoc audit of hidden speaker boundaries, independent of all answer labels."""

import argparse
import re
from itertools import permutations

from scripts.public_eval import scope_gate, scope_ledger, scope_report
from scripts.public_eval import scope_inputs as material
from scripts.public_eval.clause_report import request_metrics
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "scope-audit.json"
# One-based window, turn, paragraph. The only alias is a possibility, not an identity claim.
EMBEDDED = [[64, 4, 18], [75, 1, 11], [75, 2, 13], [106, 1, 10]]
ALIAS = [44]
HEAD = re.compile(r"^[^:：。！？!?]{0,100}(?:分析师|记者|主持人)[^：:。！？!?]{0,64}[：:]")
SHORT = re.compile(r"[\u3400-\u9fff]总")


def check_source():
    sample = load(material.SAMPLE)
    require(
        sample["provenance"] == sha(material.LOCAL.read_bytes())
        and sample["material"] == sha(material.DATA.read_bytes()),
        "changed dialogue",
    )
    nested, aliases = [], []
    for i, (record, origin) in enumerate(
        zip(load(material.DATA), load(material.LOCAL), strict=True), 1
    ):
        if record[1] != "panel":
            continue
        chunks = material.speakers.paragraphs(
            material.speakers.decode(material.pages.read(origin["id"]))
        )
        require(sha(material.canonical(chunks)) == origin["body"], "changed article")
        turns = [
            r
            for r in material.speakers.turns(chunks)
            if r and record[3][0] - 1 <= r[0] < record[3][1]
        ]
        require(len(turns) == len(record[-1]), "shifted window")
        names = {t[2] for t in turns}
        if any(SHORT.fullmatch(a) and a[0] == b[0] for a, b in permutations(names, 2)):
            aliases.append(i)
        for j, (start, end, *_) in enumerate(turns, 1):
            for k in range(start + 1, end):
                if HEAD.match(chunks[k]):
                    nested.append([i, j, k + 1])
    require(nested == EMBEDDED and aliases == ALIAS, "different input flags")


def calculate():
    replies = scope_ledger.load_results()[0]
    registered = load(material.SAMPLE)["schedule"]
    embedded = {r[0] for r in EMBEDDED}
    require(
        all(
            registered[i - 1][0] == "panel" and 1 <= j <= registered[i - 1][1] and p > 0
            for i, j, p in EMBEDDED
        )
        and all(registered[i - 1][0] == "panel" for i in ALIAS),
        "missing panel",
    )
    groups = {}
    for name, omit in [("omit_nested", embedded), ("omit_both", embedded | set(ALIAS))]:
        keep = [q for q in replies if q["record"]["key"] + 1 not in omit]
        require(len(keep) == 2 * (len(registered) - len(omit)), "unpaired")
        rows = [r for q in keep for r in q["statements"]]
        groups[name] = dict(
            n=len(keep) // 2,
            scores={m: stats(rows, m) for m in scope_gate.METHODS},
            requests={m: request_metrics(keep, m) for m in scope_gate.METHODS},
        )
    return dict(
        report=sha(scope_report.OUT.read_bytes()),
        source=sha(material.SAMPLE.read_bytes()),
        nested=EMBEDDED,
        possible_alias=ALIAS,
        groups=groups,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    capture = p.parse_args().capture
    if capture:
        check_source()
    result = calculate()
    if capture:
        save(OUT, result)
    require(result == load(OUT), "altered source sensitivity")
    print("checked", len(EMBEDDED), "nested questions", len(ALIAS), "ambiguous short name")
