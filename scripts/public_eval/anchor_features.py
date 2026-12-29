"""Create a numerical training table without text, names, dates or speaker IDs."""

from collections import Counter
from unittest.mock import patch

from meeting_agent.studio import assertion_router, claim_guard, clause_policy, exchange_check
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values
from scripts.public_eval import anchor_history as history
from scripts.public_eval.cross_subtypes import GROUPS
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

DATA = PUBLIC / "anchor-training.json"
HISTORY = "1353951398556d28b3abee83eabb0f8c664d3c111bfdb2f8c140d23ec6f0a838"


def worth_checking(turns, refs, text):
    """Include hard examples rejected specifically by earlier join validation."""
    data = {"items": [dict(text=text, refs=refs)]}
    try:
        check_values(data["items"], {v["id"]: v for v in turns})
    except AgentError:
        return False
    with patch.object(clause_policy, "GUARD", "off"):
        claim_guard.check_result("ask", data, turns)
    return (data.get("withheld") or [{}])[0].get("issue") == "exchange_join"


def extract():
    docs = history.study()
    require(sha(canonical([r.description() for r in docs])) == HISTORY, "training cohort changed")
    rows = []
    lost = Counter()
    index = 0
    for doc in docs:
        for pos, t, refs, c, (grade, kind, _, other) in doc.statements():
            index += 1
            if grade == "U":
                lost["uncertain"] += 1
                continue
            old = doc.previous[pos] == 1
            if old and (doc.status != "ok" or not worth_checking(t, refs, c)):
                lost["unavailable"] += 1
                continue
            context = exchange_check.nearby(t, {v["id"]: i for i, v in enumerate(t)}, refs)
            fields, proof, direct = assertion_router.observations(context, refs, c)
            if not fields or not any(p["cited"] for p in proof):
                lost["literal_or_no_witness"] += 1
                continue
            ordered = {k: round(float(v), 6) for k, v in sorted(fields.items()) if v}
            rows.append([index, doc.panel, int(doc.key), grade, kind, other, old, direct, ordered])
    return dict(cohort=HISTORY, total=index, excluded=lost, rows=rows)


def validate(data):
    require(
        data["cohort"] == HISTORY
        and data["total"] == 1910
        and sum(data["excluded"].values()) + len(data["rows"]) == data["total"],
        "missing exclusions",
    )
    previous = 0
    allocation = {}
    for i, panel, group, code, detail, other, held, direct, meta in data["rows"]:
        require(
            type(i) is int
            and previous < i <= data["total"]
            and panel in history.PAST
            and type(group) is int
            and 1 <= group <= 682
            and allocation.setdefault(group, panel) == panel
            and code in ("T", "C", "S", "O", "A", "P")
            and detail in (("",) if panel == "first" else GROUPS.get(code, ("",)))
            and other in ("A", "R", "U")
            and type(held) is type(direct) is bool
            and meta
            and all(type(v) is float and 0 < v <= 1 for v in meta.values()),
            "bad alignment record",
        )
        previous = i
    return data["rows"]


if __name__ == "__main__":
    tab = extract()
    validate(tab)
    save(DATA, tab)
    require(load(DATA) == tab, "changed projected training data")
    print("training", len(tab["rows"]), "excluded", tab["excluded"])
